"""Annotate IPv4 and IPv6 addresses from trace text.

This is based on whoisipv2.py with these changes:
- IPv4 and IPv6 addresses are both supported.
- The interface database is loaded once, into records that keep every column
  in a dictionary keyed by the CSV header.
- Public addresses are looked up with one bulk ip-api query (in batches of 100
  when needed).
- Proxy support is disabled by default and enabled with --proxy.
"""

import argparse
import base64
import csv
import http.client
import ipaddress
import json
import os
import re
import sys
import urllib.parse
from getpass import getpass
from pathlib import Path

# API Documentation https://ip-api.com/docs
API_URL = "http://ip-api.com"
DEFAULT_DB_PATH = Path(__file__).resolve().with_name("intdb")
DEFAULT_PROXY_HOST = os.getenv("WHOISIP_PROXY_HOST", "1.1.1.1")
DEFAULT_PROXY_PORT = int(os.getenv("WHOISIP_PROXY_PORT", "8080"))

fieldslist = [
    "status",
    "message",
    "country",
    "countryCode",
    "region",
    "regionName",
    "city",
    "isp",
    "org",
    "as",
    "query",
]
fields = ",".join(fieldslist)

headers = {
    "Content-Type": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/133.0.0.0 Safari/537.36"
    ),
}

IP_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9])[0-9A-Fa-f:.]+"
    r"(?:%[A-Za-z0-9_.-]+)?(?![A-Za-z0-9])"
)
REQUEST_ERRORS = (
    http.client.HTTPException,
    json.JSONDecodeError,
    OSError,
    UnicodeDecodeError,
    ValueError,
)

# Annotation labels and the database column headers that supply them.
# Values are tried in order and header matching ignores case, spaces, '_'
# and '-'. Add/remove entries here to change what local records annotate.
LOCAL_ANNOTATION_FIELDS = {
    "host": ("Node", "hostname", "Hostname", "host", "name", "Name"),
    "short": ("NodeIntShort", "short", "Short"),
    "interface": ("Interface", "interface"),
}

# Column used for the two-character local country code. If none of these
# columns exist, the first non-CIDR column is used as a fallback.
LOCAL_COUNTRY_FIELDS = ("ABCountryLink", "country", "Country")


def _normalize_header(value):
    return re.sub(r"[\s_-]+", "", value.strip()).casefold()


def _find_header_value(columns, candidates):
    normalized_columns = {
        _normalize_header(key): value for key, value in columns.items()
    }
    for candidate in candidates:
        value = normalized_columns.get(_normalize_header(candidate))
        if value:
            return value
    return None


def make_proxy_request(
    url,
    method="GET",
    headers=None,
    body=None,
    proxy_host=None,
    proxy_port=None,
    proxy_user=None,
    proxy_pass=None,
):
    """Make an HTTP request directly, or through a proxy when configured."""
    parsed_url = urllib.parse.urlsplit(url)
    if parsed_url.hostname is None:
        raise ValueError(f"invalid URL: {url}")

    request_headers = dict(headers or {})
    if proxy_user and proxy_pass:
        credentials = f"{proxy_user}:{proxy_pass}".encode("utf-8")
        encoded_credentials = base64.b64encode(credentials).decode("utf-8")
        request_headers["Proxy-Authorization"] = (
            f"Basic {encoded_credentials}"
        )

    connection = None
    try:
        if proxy_host and proxy_port:
            connection = _create_proxy_connection(
                parsed_url, proxy_host, proxy_port
            )
            request_target = _proxy_request_target(parsed_url)
        else:
            connection = _create_direct_connection(parsed_url)
            request_target = _direct_request_target(parsed_url)

        connection.request(
            method,
            request_target,
            body=body,
            headers=request_headers,
        )
        response = connection.getresponse()
        response_body = response.read()
        if not 200 <= response.status < 300:
            raise OSError(
                f"HTTP request failed with status {response.status}"
            )
        return json.loads(response_body.decode("utf-8"))
    finally:
        if connection is not None:
            connection.close()


def _create_proxy_connection(parsed_url, proxy_host, proxy_port):
    if parsed_url.scheme == "https":
        connection = http.client.HTTPSConnection(proxy_host, proxy_port)
        connection.set_tunnel(
            parsed_url.hostname,
            parsed_url.port or 443,
        )
        return connection
    return http.client.HTTPConnection(proxy_host, proxy_port)


def _create_direct_connection(parsed_url):
    connection_type = (
        http.client.HTTPSConnection
        if parsed_url.scheme == "https"
        else http.client.HTTPConnection
    )
    return connection_type(parsed_url.hostname, parsed_url.port)


def _proxy_request_target(parsed_url):
    if parsed_url.scheme == "https":
        return _direct_request_target(parsed_url)
    return urllib.parse.urlunsplit(parsed_url)


def _direct_request_target(parsed_url):
    target = parsed_url.path or "/"
    if parsed_url.query:
        target = f"{target}?{parsed_url.query}"
    return target


def get_multiline_input():
    print("Enter multiple lines of text. Type 'END' when finished.")

    input_lines = []
    while True:
        line = input()
        if line.strip().upper() == "END":
            break
        input_lines.append(line)

    return "\n".join(input_lines)


def extract_ip_addresses(text):
    """Extract normalized, deduplicated IPv4 and IPv6 addresses from text."""
    addresses = []
    seen = set()
    for match in IP_CANDIDATE_RE.finditer(text):
        candidate = match.group()
        address = None
        while candidate and candidate[-1] in ".:":
            address_text = candidate.split("%", 1)[0]
            try:
                address = str(ipaddress.ip_address(address_text))
                break
            except ValueError:
                candidate = candidate[:-1]
        if address is None:
            address_text = candidate.split("%", 1)[0]
            try:
                address = str(ipaddress.ip_address(address_text))
            except ValueError:
                continue
        if address not in seen:
            addresses.append(address)
            seen.add(address)
    return addresses


def load_interface_database(dbfilepath, ip_column_header=None):
    """Load the interface CSV once into a list of record dictionaries.

    Each returned record looks like:
        {
            "network": IPv4Network or IPv6Network,
            "raw": original CSV line,
            "columns": {"header": "value", ...},
        }

    A header row is detected when any header matches IPAddress (including
    IP_address and similar variants), or when ip_column_header is supplied.
    Headerless legacy files use hostname, IP_address, interface column names.
    """
    records = []
    warnings = []
    invalid_cidr_count = 0
    rows = []

    with open(dbfilepath, "r", encoding="utf-8", newline="") as database:
        for line_number, raw_line in enumerate(database, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                parts = next(csv.reader([line]))
            except csv.Error as error:
                warnings.append(
                    f"{dbfilepath}:{line_number}: invalid CSV row ({error})"
                )
                continue
            rows.append((line_number, line, [part.strip() for part in parts]))

    if not rows:
        return records, warnings

    first_line_number, _, first_parts = rows[0]
    normalized_first = [_normalize_header(part) for part in first_parts]
    explicit_header = ip_column_header is not None
    has_header = explicit_header or "ipaddress" in normalized_first

    if has_header:
        header_line_number, _, raw_headers = rows[0]
        column_names = _unique_column_names(raw_headers)
        cidr_column = None
        wanted_header = (
            ip_column_header if explicit_header else "IPAddress"
        )
        normalized_wanted = _normalize_header(wanted_header)
        for index, raw_header in enumerate(raw_headers):
            if _normalize_header(raw_header) == normalized_wanted:
                cidr_column = index
                break
        if cidr_column is None:
            warnings.append(
                f"{dbfilepath}:{header_line_number}: column header "
                f"'{wanted_header}' not found"
            )
            return records, warnings
        data_rows = rows[1:]
        host_column = next(
            (
                index
                for index in range(len(column_names))
                if index != cidr_column
            ),
            None,
        )
        first_non_cidr = (
            column_names[host_column] if host_column is not None else None
        )
    else:
        column_names = ["hostname", "IP_address", "interface"]
        cidr_column = 1
        data_rows = rows
        first_non_cidr = column_names[0]

    for line_number, line, parts in data_rows:
        if cidr_column >= len(parts):
            warnings.append(
                f"{dbfilepath}:{line_number}: expected "
                f"a column at index {cidr_column}"
            )
            continue
        cidr = parts[cidr_column]
        try:
            network = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            invalid_cidr_count += 1
            continue

        if len(parts) > len(column_names):
            extra_headers = [
                f"column{index + 1}"
                for index in range(len(column_names), len(parts))
            ]
            row_headers = column_names + extra_headers
        else:
            row_headers = column_names
        columns = {
            header: (parts[index] if index < len(parts) else "")
            for index, header in enumerate(row_headers)
        }
        records.append(
            {
                "network": network,
                "raw": line,
                "columns": columns,
                "first_column": first_non_cidr,
            }
        )

    if invalid_cidr_count:
        warnings.append(
            f"{dbfilepath}: skipped {invalid_cidr_count} rows with invalid CIDRs"
        )
    return records, warnings


def _unique_column_names(headers):
    names = []
    counts = {}
    for header in headers:
        base = header.strip() or "column"
        count = counts.get(base, 0) + 1
        counts[base] = count
        if count == 1:
            names.append(base)
        else:
            names.append(f"{base}_{count}")
    return names


def find_local_record(address, records):
    """Return the most-specific matching record; first match wins ties."""
    if isinstance(address, str):
        address = ipaddress.ip_address(address.split("%", 1)[0])
    best_match = None
    for record in records:
        network = record["network"]
        if (
            network.version == address.version
            and address in network
            and (
                best_match is None
                or network.prefixlen > best_match["network"].prefixlen
            )
        ):
            best_match = record
    return best_match


def findipadlist(findaddr="1.1.1.1", dbfilepath=DEFAULT_DB_PATH):
    """Compatibility helper returning the matching raw database line."""
    try:
        address = ipaddress.ip_address(findaddr.split("%", 1)[0])
    except ValueError:
        return []
    records, _ = load_interface_database(dbfilepath)
    match = find_local_record(address, records)
    return [match["raw"]] if match is not None else []


def build_local_info(record):
    """Build a dictionary of configured annotation values for a record."""
    if record is None:
        return {}
    columns = record["columns"]
    info = {}
    for label, candidates in LOCAL_ANNOTATION_FIELDS.items():
        value = _find_header_value(columns, candidates)
        if value:
            info[label] = value
    return info


def local_country(record):
    if record is None:
        return None
    columns = record["columns"]
    value = _find_header_value(columns, LOCAL_COUNTRY_FIELDS)
    if not value:
        first_column = record.get("first_column")
        value = columns.get(first_column) if first_column else None
    return value[:2] if value else None


def formatlistdictbykeys(primarykey="query", inputlist=[]):
    data = {}
    for item in inputlist:
        if isinstance(item, dict) and primarykey in item:
            data[item[primarykey]] = item
    return data


def get_proxy_options(enabled, proxy_host, proxy_port):
    if not enabled:
        return {
            "proxy_host": None,
            "proxy_port": None,
            "proxy_user": None,
            "proxy_pass": None,
        }

    proxy_user = os.getenv("USERNAME") or os.getenv("USER") or input(
        "Proxy username: "
    )
    print(f"password required for webproxy server:{proxy_host}:{proxy_port}")
    proxy_pass = getpass(f"{proxy_user}@password:")
    return {
        "proxy_host": proxy_host,
        "proxy_port": proxy_port,
        "proxy_user": proxy_user,
        "proxy_pass": proxy_pass,
    }


def _request_options(proxy_options):
    return {
        key: value
        for key, value in proxy_options.items()
        if value is not None
    }


def lookup_locations(ip_addresses, proxy_options):
    """Query ip-api in bulk, batching by the API's 100-address limit."""
    locations = {}
    failures = 0
    for start in range(0, len(ip_addresses), 100):
        batch = ip_addresses[start:start + 100]
        try:
            response = make_proxy_request(
                f"{API_URL}/batch?fields={fields}",
                method="POST",
                headers=headers,
                body=json.dumps(batch),
                **_request_options(proxy_options),
            )
        except REQUEST_ERRORS:
            failures += len(batch)
            continue

        if not isinstance(response, list) or len(response) != len(batch):
            failures += len(batch)
            continue

        for address, result in zip(batch, response):
            if not isinstance(result, dict) or result.get("status") != "success":
                failures += 1
                continue
            locations[address] = result
    return locations, failures


def build_location_info(location):
    if not location:
        return {}
    return {
        "as": location.get("as"),
        "country": location.get("countryCode"),
        "region": location.get("region"),
    }


def merge_annotation_info(location, record):
    """Merge location and local annotation dictionaries, local winning."""
    location_info = build_location_info(location)
    if record is None:
        return location_info

    local_info = build_local_info(record)
    country = local_country(record)
    if country is not None:
        local_info["country"] = country

    local_columns = {
        _normalize_header(key): value
        for key, value in record["columns"].items()
        if value
    }
    for key in ("as", "region"):
        if key in local_columns:
            local_info[key] = local_columns[key]

    return {**location_info, **local_info}


def format_annotation(location, record=None):
    info = merge_annotation_info(location, record)
    if not info:
        return None
    if record is not None:
        keys = ["as", "country"]
        keys.extend(
            label for label in LOCAL_ANNOTATION_FIELDS
            if label not in keys
        )
        keys.extend(
            key for key in info
            if key not in keys and key != "region"
        )
    else:
        keys = ["as", "country", "region"]

    return ",".join(
        f"{key}:{info[key]}"
        for key in keys
        if key in info
    )


def process_multiline(args, proxy_options, records):
    inputlines = get_multiline_input()
    lines = inputlines.splitlines()
    addresses_by_line = [extract_ip_addresses(line) for line in lines]
    all_addresses = list(dict.fromkeys(
        address
        for addresses in addresses_by_line
        for address in addresses
    ))

    local_matches = {
        address: find_local_record(
            ipaddress.ip_address(address),
            records,
        )
        for address in all_addresses
    }
    public_addresses = [
        address
        for address in all_addresses
        if ipaddress.ip_address(address).is_global
    ]
    locations, failed_lookups = lookup_locations(
        public_addresses,
        proxy_options,
    )
    if failed_lookups:
        noun = "lookup" if failed_lookups == 1 else "lookups"
        print(
            f"Warning: {failed_lookups} public IP {noun} failed.",
            file=sys.stderr,
        )

    print(f'{"*" * 10}output{"*" * 10}')
    nodelist = []
    for line, addresses in zip(lines, addresses_by_line):
        annotations = []
        for address in addresses:
            location = locations.get(address)
            local_match = local_matches.get(address)
            is_public = ipaddress.ip_address(address).is_global

            if local_match is not None or (is_public and location is not None):
                annotation = format_annotation(location, local_match)
                if local_match is not None:
                    info = build_local_info(local_match)
                    node = info.get("host")
                    if node:
                        nodelist.append(
                            node.lower().replace("-core0", "c")
                        )
            else:
                continue

            if len(addresses) > 1:
                annotation = f"[{address}] {annotation}"
            annotations.append(annotation)

        if annotations:
            print(f"{line} -> {'; '.join(annotations)}")
        else:
            print(line)

    if nodelist:
        nodelist = list(dict.fromkeys(nodelist))
        path = "<>".join(nodelist)
        print(f"\nPath:{path}")


def process_ip(ip_address, args, proxy_options, records):
    address = ipaddress.ip_address(ip_address.split("%", 1)[0])
    location_data = None
    if address.is_global:
        encoded_address = urllib.parse.quote(str(address), safe=":")
        try:
            location_data = make_proxy_request(
                f"{API_URL}/json/{encoded_address}?fields={fields}",
                headers=headers,
                **_request_options(proxy_options),
            )
        except REQUEST_ERRORS as error:
            print(f"Error fetching IP details for {address}: {error}",
                  file=sys.stderr)
        if isinstance(location_data, dict):
            if location_data.get("status") != "success":
                print(
                    f'IP lookup failed for {address}: '
                    f'{location_data.get("message", "unknown error")}',
                    file=sys.stderr,
                )
                location_data = None
        else:
            location_data = None

    local_match = find_local_record(address, records)
    if location_data:
        if args.fulldetail:
            for key, value in location_data.items():
                print(f"{key}:{value}")
            return
        print(
            f'ip:{location_data.get("query")},'
            f'as:{location_data.get("as")},'
            f'country:{location_data.get("countryCode")},'
            f'region:{location_data.get("region")},'
            f'isp:{location_data.get("isp")}'
        )
        return

    if local_match is not None:
        print(format_annotation(location_data, local_match))
        return

    print(f"Failed to retrieve location information for {address}")


def build_parser():
    parser = argparse.ArgumentParser(
        description="Get location information for an IP address."
    )
    parser.add_argument(
        "ip_address",
        nargs="?",
        default="",
        help="The IP address to look up.",
    )
    parser.add_argument(
        "-m",
        "--multiline",
        default=False,
        action="store_true",
        help="multiline input to look up",
    )
    parser.add_argument(
        "-f",
        "--fulldetail",
        default=False,
        action="store_true",
        help="show full details, only available for single input",
    )
    parser.add_argument(
        "-p",
        "--proxy",
        default=False,
        action="store_true",
        help="enable proxy (disabled by default)",
    )
    parser.add_argument(
        "--proxy-host",
        default=DEFAULT_PROXY_HOST,
        help=f"proxy host when --proxy is used (default: {DEFAULT_PROXY_HOST})",
    )
    parser.add_argument(
        "--proxy-port",
        type=int,
        default=DEFAULT_PROXY_PORT,
        help=f"proxy port when --proxy is used (default: {DEFAULT_PROXY_PORT})",
    )
    parser.add_argument(
        "-d",
        "--dbfilepath",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="path to the local interface database",
    )
    parser.add_argument(
        "--ip-column-header",
        metavar="HEADER",
        help="CSV header name of the CIDR column (default: IPAddress/IP_address)",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    print("use -h option for help")

    proxy_options = get_proxy_options(
        args.proxy,
        args.proxy_host,
        args.proxy_port,
    )

    try:
        records, warnings = load_interface_database(
            args.dbfilepath,
            args.ip_column_header,
        )
    except (OSError, UnicodeDecodeError) as error:
        records = []
        warnings = [
            f"could not read local interface database '{args.dbfilepath}': {error}"
        ]
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)

    if args.multiline:
        process_multiline(args, proxy_options, records)
    elif args.ip_address:
        try:
            process_ip(args.ip_address, args, proxy_options, records)
        except ValueError as error:
            print(f"Error: invalid IP address '{args.ip_address}': {error}",
                  file=sys.stderr)
            return 1
    else:
        print("IP Address not provided")
    return 0


if __name__ == "__main__":
    sys.exit(main())

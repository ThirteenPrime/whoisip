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
from getpass import getpass, getuser
from pathlib import Path


API_URL = "http://ip-api.com"
DEFAULT_DB_PATH = Path(__file__).resolve().with_name("intdb")
FIELDS = ",".join([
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
])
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


def main(argv=None):
    args = build_parser().parse_args(argv)
    print("use -h option for help")
    proxy_options = get_request_options(args.proxy)

    try:
        dbfilepath = resolve_db_filepath(
            args.dbfilepath,
            args.dbfilepath_template,
        )
        if args.multiline:
            process_multiline(
                proxy_options,
                dbfilepath,
                args.ip_column_header,
            )
        elif args.ip_address:
            process_ip(args.ip_address, args.fulldetail, proxy_options)
        else:
            print("IP Address not provided")
    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


def parse_proxy(value):
    proxy_url = value if "://" in value else f"//{value}"
    parsed = urllib.parse.urlsplit(proxy_url)

    try:
        port = parsed.port
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "proxy port must be a valid integer"
        ) from error

    if parsed.hostname is None or port is None:
        raise argparse.ArgumentTypeError("proxy must be in HOST:PORT format")

    return parsed.hostname, port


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
        action="store_true",
        help="Read multiple lines of text to look up.",
    )
    parser.add_argument(
        "-f",
        "--fulldetail",
        action="store_true",
        help="Show full details for a single IP address.",
    )
    parser.add_argument(
        "-p",
        "--proxy",
        type=parse_proxy,
        metavar="HOST:PORT",
        help="Use a proxy in HOST:PORT format.",
    )
    db_path_options = parser.add_mutually_exclusive_group()
    db_path_options.add_argument(
        "--dbfilepath",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to the local network database.",
    )
    db_path_options.add_argument(
        "--dbfilepath-template",
        metavar="PATH_TEMPLATE",
        help=(
            "Build the database path from a template containing "
            "{username}, for example 'C:\\Users\\{username}\\intdb'."
        ),
    )
    parser.add_argument(
        "--ip-column-header",
        metavar="HEADER",
        help=(
            "Read a header row and use this column as the CIDR field "
            "(for example: ip_address)."
        ),
    )
    return parser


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


def resolve_db_filepath(dbfilepath=DEFAULT_DB_PATH, dbfilepath_template=None):
    if dbfilepath_template is None:
        return Path(dbfilepath).expanduser()
    return Path(dbfilepath_template.format(username=getuser())).expanduser()


def findipadlist(
    findaddr="1.1.1.1",
    dbfilepath=DEFAULT_DB_PATH,
    ip_column_header=None,
):
    address = ipaddress.ip_address(findaddr.split("%", 1)[0])
    matching_networks = []
    cidr_column = 1
    header_pending = ip_column_header is not None

    with open(dbfilepath, "r", encoding="utf-8") as database:
        for line_number, raw_line in enumerate(database, start=1):
            line = raw_line.strip()
            if not line:
                continue

            try:
                parts = next(csv.reader([line]))
            except csv.Error as error:
                raise ValueError(
                    f"{dbfilepath}:{line_number}: invalid CSV row"
                ) from error

            if header_pending:
                normalized_headers = [part.strip().casefold() for part in parts]
                requested_header = ip_column_header.strip().casefold()
                if requested_header not in normalized_headers:
                    raise ValueError(
                        f"{dbfilepath}:{line_number}: column header "
                        f"'{ip_column_header}' not found"
                    )
                cidr_column = normalized_headers.index(requested_header)
                header_pending = False
                continue

            if len(parts) <= cidr_column:
                raise ValueError(
                    f"{dbfilepath}:{line_number}: expected "
                    f"a column at index {cidr_column}"
                )
            cidr = parts[cidr_column].strip()
            try:
                network = ipaddress.ip_network(cidr, strict=False)
            except ValueError as error:
                raise ValueError(
                    f"{dbfilepath}:{line_number}: invalid CIDR '{cidr}'"
                ) from error

            if address.version == network.version and address in network:
                matching_networks.append((network.prefixlen, line))

    if header_pending:
        raise ValueError(
            f"{dbfilepath}: column header '{ip_column_header}' not found"
        )

    if not matching_networks:
        return []

    most_specific_prefix = max(prefix for prefix, _ in matching_networks)
    return [
        line
        for prefix, line in matching_networks
        if prefix == most_specific_prefix
    ][:1]


def get_proxy_credentials():
    proxy_user = os.getenv("USERNAME") or os.getenv("USER")
    if proxy_user is None:
        proxy_user = input("Proxy username: ")
    proxy_pass = getpass(f"{proxy_user}@password:")
    return proxy_user, proxy_pass


def get_request_options(proxy):
    if proxy is None:
        return {
            "proxy_host": None,
            "proxy_port": None,
            "proxy_user": None,
            "proxy_pass": None,
        }

    proxy_host, proxy_port = proxy
    proxy_user, proxy_pass = get_proxy_credentials()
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


def _lookup_locations(ip_addresses, proxy_options):
    locations = {}
    failures = 0
    for start in range(0, len(ip_addresses), 100):
        batch = ip_addresses[start:start + 100]
        try:
            response = make_proxy_request(
                f"{API_URL}/batch?fields={FIELDS}",
                method="POST",
                headers={"Content-Type": "application/json"},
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


def process_multiline(
    proxy_options,
    dbfilepath=DEFAULT_DB_PATH,
    ip_column_header=None,
):
    input_text = get_multiline_input()
    lines = input_text.splitlines()
    addresses_by_line = [extract_ip_addresses(line) for line in lines]
    all_addresses = list(dict.fromkeys(
        address
        for addresses in addresses_by_line
        for address in addresses
    ))

    local_matches = {
        address: findipadlist(address, dbfilepath, ip_column_header)
        for address in all_addresses
    }
    public_addresses = [
        address
        for address in all_addresses
        if ipaddress.ip_address(address).is_global
    ]
    locations, failed_lookups = _lookup_locations(
        public_addresses,
        proxy_options,
    )
    if failed_lookups:
        noun = "lookup" if failed_lookups == 1 else "lookups"
        print(
            f"Warning: {failed_lookups} public IP {noun} failed.",
            file=sys.stderr,
        )

    print("**********output**********")
    for line, addresses in zip(lines, addresses_by_line):
        details = []
        for address in addresses:
            location = locations.get(address)
            local_match = local_matches[address]
            is_public = ipaddress.ip_address(address).is_global

            if is_public and location is None:
                continue
            if not is_public and not local_match:
                continue

            details.append(
                format_multiline_match(
                    address,
                    location,
                    local_match,
                )
            )

        if details:
            print(f"{line} -> {'; '.join(details)}")
        else:
            print(line)


def format_multiline_match(ip_address, location, local_matches):
    if local_matches:
        local_host = local_matches[0].split(",", 1)[0]
        as_name = location.get("as") if location else None
        return (
            f"[{ip_address}] as:{as_name},"
            f"country:{local_host[:3]},host:{local_host}"
        )

    return (
        f'[{ip_address}] as:{location.get("as")},'
        f'country:{location.get("countryCode")},'
        f'region:{location.get("region")}'
    )


def process_ip(ip_address, full_detail, proxy_options):
    address = ipaddress.ip_address(ip_address.split("%", 1)[0])
    encoded_address = urllib.parse.quote(str(address), safe=":")
    try:
        location_data = make_proxy_request(
            f"{API_URL}/json/{encoded_address}?fields={FIELDS}",
            **_request_options(proxy_options),
        )
    except REQUEST_ERRORS as error:
        print(
            f"Error fetching IP details for {address}: {error}",
            file=sys.stderr,
        )
        return

    if not isinstance(location_data, dict):
        print(
            f"Error fetching IP details for {address}: invalid response",
            file=sys.stderr,
        )
        return
    if location_data.get("status") != "success":
        message = location_data.get("message", "lookup failed")
        print(
            f"IP lookup failed for {address}: {message}",
            file=sys.stderr,
        )
        return

    if full_detail:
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


if __name__ == "__main__":
    sys.exit(main())

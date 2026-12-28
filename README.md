# whoisip

`whoisip.py` adds IP information to pasted trace output. It supports IPv4 and
IPv6 addresses, runs on Linux and Windows, and does not run traceroute itself.

## Requirements

- Python 3.8 or newer
- Network access to `ip-api.com` for public-IP lookups

The program uses only the Python standard library. In multiline mode, public IP
addresses are sent to ip-api.com; non-public addresses are only checked against
the local interface database.

## Look up one address

```sh
python whoisip.py 8.8.8.8
python whoisip.py 2001:4860:4860::8888
```

Use `-f` to print all fields returned by ip-api.com:

```sh
python whoisip.py -f 8.8.8.8
```

For a public address, the compact result includes IP, AS, country, region, and
ISP. For a non-public address or a failed public lookup, a matching local
database record is printed instead.

## Enrich traceroute output

Run a trace with your operating system's tool, then copy its output into
whoisip. `whoisip.py` accepts any text lines containing IPv4 or IPv6 addresses
and does not depend on traceroute's output format.

On Linux:

```sh
traceroute -6 example.com
python whoisip.py -m
```

On Windows:

```powershell
tracert -6 example.com
python whoisip.py -m
```

Paste the trace output, then enter `END` on its own line. The program prints
each original line once and appends details for each distinct address on it.
When a line contains more than one address, each annotation is prefixed with
`[address]`. Local hosts that are found are also collected into a `Path:` line.

The platform launchers forward their arguments to `whoisip.py`:

```sh
./whoisip -m
```

```powershell
.\whois.bat -m
.\whois.ps1 -m
```

## Interface database

The default database is `intdb` beside `whoisip.py`. Select another file with
`-d/--dbfilepath`:

```sh
python whoisip.py -m --dbfilepath networks.csv
```

Headered CSV databases identify the CIDR column with an `IPAddress` header,
including variants such as `IP_address`. Header matching is case-insensitive
and ignores spaces, underscores, and hyphens. Use `--ip-column-header HEADER`
to select a differently named CIDR column. If no `IPAddress` header is present,
the legacy headerless format is assumed: `hostname,CIDR,interface` per line.

Every database row is loaded once into a dictionary keyed by its CSV headers.
IPv4 and IPv6 CIDRs are both accepted. When an address matches overlapping
entries, an exact host-address match is preferred first, then the most-specific
CIDR; remaining equal-prefix ties use the first matching row. Invalid CIDR rows
are skipped and reported in one warning.

Local annotations are merged with ip-api location data, with local database
values taking precedence for matching annotation keys. By default, local
annotations include:

- `country`: two-character value from `ABCountryLink`/`country`, falling back
  to the first non-CIDR column
- `host`: first matching column from `Node`, `hostname`, `Host`, or `Name`
- `short`: first matching column from `NodeIntShort`, `short`, or `Short`
- `interface`: first matching `Interface` column

Edit `LOCAL_ANNOTATION_FIELDS` and `LOCAL_COUNTRY_FIELDS` near the top of
`whoisip.py` to add, remove, or reorder database-backed annotations.

## Proxy

Proxy support is disabled by default. Enable it with `-p/--proxy`:

```sh
python whoisip.py -p 8.8.8.8
python whoisip.py -p --proxy-host proxy.example.com --proxy-port 8080 -m
```

The proxy host and port default to `1.1.1.1:8080` and can also be set with the
`WHOISIP_PROXY_HOST` and `WHOISIP_PROXY_PORT` environment variables. When the
proxy is enabled, the program prompts for the proxy password; the username
comes from `USERNAME`/`USER` or a prompt.

# whoisip

`whoisip.py` adds IP information to pasted trace output. It supports IPv4 and
IPv6 addresses, runs on Linux and Windows, and does not run traceroute itself.

## Requirements

- Python 3.8 or newer
- Network access to `ip-api.com` for public-IP lookups

The program uses only the Python standard library. In multiline mode, public IP
addresses are sent to ip-api.com; non-public addresses are only checked against
the local database.

## Look up one address

```sh
python whoisip.py 8.8.8.8
python whoisip.py 2001:4860:4860::8888
```

Use `-f` to print all fields returned by ip-api.com:

```sh
python whoisip.py -f 8.8.8.8
```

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
Failed public lookups are counted in a warning on stderr.

The platform launchers forward their arguments to `whoisip.py`:

```sh
./whoisip -m
```

```powershell
.\whois.bat -m
.\whois.ps1 -m
```

## Local network database

`intdb` contains one `hostname,CIDR,interface` entry per line. Both IPv4 and
IPv6 CIDRs are accepted. When an address matches overlapping entries, the
most-specific CIDR is used; equal-prefix ties use the first matching row.
Local matches retain the existing output convention where `country` contains
the first three characters of the hostname.

Headered CSV databases can identify the CIDR column with an `IPAddress` header,
in any column position. Header names are matched case-insensitively after
trimming whitespace. If there is no `IPAddress` header, whoisip uses the
legacy second-column format. Use `--ip-column-header HEADER` to select a
differently named CIDR column in a headered database. The first data column
continues to supply the `host` value and its first three characters for
`country`.

In multiline mode, `--annotation-header HEADER` appends one selected
header/value pair from the matching local record:

```sh
python whoisip.py -m --dbfilepath networks.csv --annotation-header site
```

The database is loaded once per multiline run. Invalid CIDR rows are skipped
and reported in one stderr warning with their total count. Malformed CSV and
short rows continue to produce individual warnings. If the database cannot be
read or an explicitly selected CIDR header is missing, whoisip warns and
continues public-IP lookups without local annotations. Missing annotation
headers are also warned about; empty values are omitted. Duplicate selected
headers use the first column with a warning. Metadata values containing
annotation separators or quotes are quoted, with embedded quotes doubled.

## Proxy

Use `-p HOST:PORT` to route requests through an HTTP proxy. The program prompts
for the proxy password:

```sh
python whoisip.py -p proxy.example.com:8080 8.8.8.8
```

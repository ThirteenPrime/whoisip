# `whoisip.py` flow

```text
__main__
  -> main(argv)
     -> build_parser().parse_args(argv)
     -> get_request_options(proxy)
        |-- no proxy -> empty proxy options
        `-- proxy -> get_proxy_credentials()
                     -> username from environment or prompt; password prompt
     -> resolve_db_filepath()
     -> route arguments
        |-- --multiline -> process_multiline()
        |                 [--annotation-header adds a local metadata field]
        |-- IP supplied -> process_ip()
        `-- no IP -> print "IP Address not provided"
     -> OSError/ValueError -> stderr; return 1
     `-> otherwise return 0

process_ip()
  -> validate and normalize IP; URL-encode it
  -> make_proxy_request() [GET ip-api.com /json/{ip}]
     |-- request/HTTP/JSON error -> print error to stderr
     |-- invalid response or unsuccessful status -> print error to stderr
     |-- -f -> print all returned fields
     `-- otherwise -> print compact IP/AS/country/region/ISP details

process_multiline()
  -> get_multiline_input() [stdin until END]
  -> extract_ip_addresses() per line [validate, normalize, deduplicate]
  -> deduplicate addresses across lines
  -> if no addresses -> skip database and API I/O
  -> otherwise _load_network_records() once
     |-- find IPAddress header, else use legacy column 2
     |-- --ip-column-header overrides CIDR header selection
     |-- missing explicit header -> warn; disable local matches
     |-- malformed CSV/short rows -> warn per row and skip
     |-- invalid CIDR rows -> count; emit one summary warning if nonzero
     |-- database read error -> warn; continue without local matches
     `-> resolve optional annotation header [warn if missing]
  -> _find_local_record() per address [in-memory; most-specific, first tie]
  -> select public addresses
  -> _lookup_locations()
     -> batch up to 100 addresses
     -> make_proxy_request() [POST ip-api.com /batch]
        |-- request error or invalid response -> count failed batch/lookups
        `-- successful response -> map successful results to addresses
  -> warn about failed lookups, if any
  -> format and print each original line
     |-- public address without API result -> omit from details
     |-- private address without local match -> omit from details
     `-- matching address -> format_multiline_match()
        `-> append selected header:value when present and nonempty; quote separators

make_proxy_request()
  -> parse URL; add proxy authorization when credentials are available
  -> create direct connection or proxy connection
     `-- HTTPS proxy -> establish tunnel to destination
  -> send request; read response
     |-- non-2xx status -> raise OSError
     `-- success -> decode JSON
  `-> close connection [finally]
```

Both CLI paths use `make_proxy_request()` for network lookups. The default local
database is `intdb` beside the script; `--dbfilepath` or
`--dbfilepath-template` can select another path. The multiline path checks all
extracted addresses against one in-memory load of that database, then sends only
public addresses to ip-api.com. `--annotation-header HEADER` adds a selected
local record field to multiline annotations.

Scope: traced the entry point and lookup paths in [`whoisip.py`](../../whoisip.py). The platform launchers and other scripts were not traced.

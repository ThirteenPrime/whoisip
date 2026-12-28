# `whoisip.py` flow

```text
__main__
  -> main(argv)
     -> build_parser().parse_args(argv)
     -> get_proxy_options(proxy, proxy_host, proxy_port)
        |-- --proxy not supplied -> empty proxy options, no prompt
        `-- --proxy supplied -> read username from USERNAME/USER or prompt
                                -> prompt for password
     -> load_interface_database(dbfilepath, ip_column_header) once
        |-- detect IPAddress/IP_address header; otherwise legacy column 2
        |-- --ip-column-header overrides automatic CIDR header selection
        |-- store every row as a dictionary keyed by CSV headers
        |-- skip malformed CSV rows and invalid CIDRs with warnings
        `-- warn and continue with no local records on read/header failure
     -> route arguments
        |-- --multiline -> process_multiline(args, proxy_options, records)
        |-- IP supplied -> process_ip(ip_address, args, proxy_options, records)
        `-- no IP -> print "IP Address not provided"
     `-> return 0, or 1 for invalid single IP input

process_multiline()
  -> get_multiline_input() [stdin until END]
  -> extract_ip_addresses() per line [normalize, deduplicate IPv4/IPv6]
  -> find_local_record() per address [in-memory; exact host IP first,
                                      then most-specific CIDR, then first tie]
  -> select public addresses, skipping private/local-only addresses
  -> lookup_locations(public_addresses, proxy_options)
     -> batch addresses in groups of 100
     -> make_proxy_request() [POST ip-api.com /batch]
        |-- request error or invalid response -> count failed lookups
        `-- successful results -> map result dictionary by address
  -> warn on stderr if any public lookups failed
  -> for each line, each address:
     |-- local match exists -> format_annotation(location, local_match)
     |   -> merge_annotation_info(location, local_match)
     |      -> location fields first, local fields overwrite matching keys
     |   -> append host to path list
     |-- no local match, public with location -> format_annotation(location)
     |-- otherwise -> leave address unannotated
     -> prefix "[address] " when the line has multiple addresses
  -> print original line with "; " joined annotations, or unchanged
  -> print deduplicated "Path:" from local host values when present

process_ip()
  -> parse and normalize IP address
  -> if public, make_proxy_request() [GET ip-api.com /json/{ip}]
     |-- request/HTTP/JSON error or failed status -> warn on stderr
     `-- success + -f -> print all fields and return
     `-- success -> print compact ip/as/country/region/isp and return
  -> find_local_record() in loaded records
     |-- match -> format_annotation(None, local_match)
     `-- no match -> print failure message

merge_annotation_info(location, record)
  -> build_location_info(location) [as, country, region]
  -> build_local_info(record) [configured LOCAL_ANNOTATION_FIELDS]
  -> local_country(record) [LOCAL_COUNTRY_FIELDS, then first column]
  -> local CSV columns matching as/region override location values
  -> return {**location_info, **local_info}

make_proxy_request()
  -> parse URL; add Basic proxy authorization when credentials supplied
  -> create direct connection or proxy connection
     `-- HTTPS proxy -> establish tunnel to destination
  -> send request; read response
     |-- non-2xx status -> raise OSError
     `-- success -> decode JSON
  `-> close connection [finally]
```

`findipadlist()` remains as a helper that loads the database and returns the
matching raw row. Proxy mode is off by default; `--proxy-host`/`--proxy-port`
or `WHOISIP_PROXY_HOST`/`WHOISIP_PROXY_PORT` configure the endpoint.

Scope: traced the entry point and lookup paths in [`whoisip.py`](../../whoisip.py). The platform launchers and other scripts were not traced.

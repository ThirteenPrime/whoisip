import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import whoisip


class ExtractIpAddressesTests(unittest.TestCase):
    def test_extracts_ipv4_ipv6_and_scoped_addresses_once(self):
        line = (
            "hop (192.0.2.1) [2001:db8::1] "
            "fe80::1%eth0 192.0.2.1. 999.999.999.999"
        )

        self.assertEqual(
            whoisip.extract_ip_addresses(line),
            ["192.0.2.1", "2001:db8::1", "fe80::1"],
        )


class LocalNetworkTests(unittest.TestCase):
    def test_matches_both_families_using_most_specific_cidr(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "intdb"
            database.write_text(
                "wide-v4,10.0.0.0/8,if0\n"
                "narrow-v4,10.2.0.0/16,if1\n"
                "wide-v6,2001:db8::/32,if2\n"
                "narrow-v6,2001:db8:1::/48,if3\n"
                "exact-v6,2001:db8:1::1/128,if4\n",
                encoding="utf-8",
            )

            self.assertEqual(
                whoisip.findipadlist("10.2.3.4", database),
                ["narrow-v4,10.2.0.0/16,if1"],
            )
            self.assertEqual(
                whoisip.findipadlist("2001:db8:1::2", database),
                ["narrow-v6,2001:db8:1::/48,if3"],
            )
            self.assertEqual(
                whoisip.findipadlist("2001:db8:1::1", database),
                ["exact-v6,2001:db8:1::1/128,if4"],
            )
            self.assertEqual(
                whoisip.findipadlist("2001:db8:2::1", database),
                ["wide-v6,2001:db8::/32,if2"],
            )


class ApiBatchTests(unittest.TestCase):
    def test_splits_batches_at_provider_limit(self):
        addresses = [
            "8.8.{}.{}".format(index // 254, index % 254 + 1)
            for index in range(101)
        ]

        def response_for_batch(*args, **kwargs):
            batch = json.loads(kwargs["body"])
            return [{"status": "success"} for _ in batch]

        with patch(
            "whoisip.make_proxy_request",
            side_effect=response_for_batch,
        ) as request:
            locations, failures = whoisip._lookup_locations(addresses, {})

        self.assertEqual(len(locations), 101)
        self.assertEqual(failures, 0)
        self.assertEqual(
            [len(json.loads(call.kwargs["body"])) for call in request.call_args_list],
            [100, 1],
        )


class ProcessMultilineTests(unittest.TestCase):
    def test_headered_cidr_accepts_host_bits(self):
        input_text = "hop 1 10.1.1.2"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress\n"
                "router,10.1.1.1/24\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with contextlib.redirect_stdout(stdout):
                    whoisip.process_multiline({}, database)

        self.assertIn(
            "[10.1.1.2] as:None,country:rou,host:router",
            stdout.getvalue(),
        )

    def test_equal_prefix_matches_keep_first_row_metadata(self):
        input_text = "hop 1 10.1.1.1"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress,Site\n"
                "first,10.0.0.0/8,first-site\n"
                "second,10.0.0.0/8,second-site\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with contextlib.redirect_stdout(stdout):
                    whoisip.process_multiline(
                        {},
                        database,
                        annotation_header="Site",
                    )

        self.assertIn(
            "[10.1.1.1] as:None,country:fir,host:first,Site:first-site",
            stdout.getvalue(),
        )
        self.assertNotIn("second-site", stdout.getvalue())

    def test_empty_selected_metadata_value_is_omitted(self):
        input_text = "hop 1 10.1.1.1"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress,Site\n"
                "router,10.0.0.0/8,\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with contextlib.redirect_stdout(stdout):
                    with contextlib.redirect_stderr(stderr):
                        whoisip.process_multiline(
                            {},
                            database,
                            annotation_header="Site",
                        )

        self.assertIn(
            "[10.1.1.1] as:None,country:rou,host:router",
            stdout.getvalue(),
        )
        self.assertNotIn("Site:", stdout.getvalue())
        self.assertEqual(stderr.getvalue(), "")

    def test_missing_cidr_override_warns_and_skips_local_matching(self):
        input_text = "hop 1 8.8.8.8"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress\n"
                "router,8.8.8.0/24\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with patch(
                    "whoisip.make_proxy_request",
                    return_value=[
                        {
                            "status": "success",
                            "as": "AS15169 Google LLC",
                            "countryCode": "US",
                            "region": "CA",
                        }
                    ],
                ):
                    with contextlib.redirect_stdout(stdout):
                        with contextlib.redirect_stderr(stderr):
                            whoisip.process_multiline(
                                {},
                                database,
                                ip_column_header="network",
                            )

        self.assertIn(
            "[8.8.8.8] as:AS15169 Google LLC,country:US,region:CA",
            stdout.getvalue(),
        )
        self.assertIn("column header 'network' not found", stderr.getvalue())

    def test_input_without_addresses_does_not_read_database_or_call_provider(self):
        input_text = "trace contains no address"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "missing.csv"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with patch("whoisip.make_proxy_request") as request:
                    with contextlib.redirect_stdout(stdout):
                        with contextlib.redirect_stderr(stderr):
                            whoisip.process_multiline({}, database)

        self.assertIn(input_text, stdout.getvalue())
        self.assertEqual(stderr.getvalue(), "")
        request.assert_not_called()

    def test_unreadable_database_warns_and_continues_public_lookups(self):
        input_text = "hop 1 8.8.8.8"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "missing.csv"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with patch(
                    "whoisip.make_proxy_request",
                    return_value=[
                        {
                            "status": "success",
                            "as": "AS15169 Google LLC",
                            "countryCode": "US",
                            "region": "CA",
                        }
                    ],
                ) as request:
                    with contextlib.redirect_stdout(stdout):
                        with contextlib.redirect_stderr(stderr):
                            whoisip.process_multiline({}, database)

        self.assertEqual(
            json.loads(request.call_args.kwargs["body"]),
            ["8.8.8.8"],
        )
        self.assertIn(
            "[8.8.8.8] as:AS15169 Google LLC,country:US,region:CA",
            stdout.getvalue(),
        )
        self.assertIn("could not read local network database", stderr.getvalue())

    def test_quotes_metadata_values_that_contain_annotation_delimiters(self):
        input_text = "hop 1 10.1.1.1"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                'Name,IPAddress,Site\n'
                'router,10.0.0.0/8,"West, Ops; ""Main"""\n',
                encoding="utf-8",
            )
            stdout = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with contextlib.redirect_stdout(stdout):
                    whoisip.process_multiline(
                        {},
                        database,
                        annotation_header="Site",
                    )

        self.assertIn(
            '[10.1.1.1] as:None,country:rou,host:router,Site:"West, Ops; ""Main"""',
            stdout.getvalue(),
        )

    def test_missing_metadata_header_warns_and_keeps_local_annotation(self):
        input_text = "hop 1 10.1.1.1"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress\n"
                "router,10.0.0.0/8\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with contextlib.redirect_stdout(stdout):
                    with contextlib.redirect_stderr(stderr):
                        whoisip.process_multiline(
                            {},
                            database,
                            annotation_header="Site",
                        )

        self.assertIn(
            "[10.1.1.1] as:None,country:rou,host:router",
            stdout.getvalue(),
        )
        self.assertIn("column header 'Site' not found", stderr.getvalue())

    def test_uses_first_duplicate_headers_and_warns(self):
        input_text = "hop 1 10.1.1.1"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress, IPADDRESS ,Site, site \n"
                "router,10.0.0.0/8,192.168.0.0/16,first,second\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with contextlib.redirect_stdout(stdout):
                    with contextlib.redirect_stderr(stderr):
                        whoisip.process_multiline(
                            {},
                            database,
                            annotation_header="SITE",
                        )

        self.assertIn(
            "[10.1.1.1] as:None,country:rou,host:router,Site:first",
            stdout.getvalue(),
        )
        self.assertIn("duplicate column header 'IPAddress'", stderr.getvalue())
        self.assertIn("duplicate column header 'Site'", stderr.getvalue())

    def test_skips_invalid_database_rows_and_continues_public_lookups(self):
        input_text = "hop 1 8.8.8.8 10.1.1.1"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress,Site\n"
                "broken,not-a-cidr,ignored\n"
                "broken-again,still-not-a-cidr,ignored\n"
                '"malformed,10.1.1.1/32,lab\n'
                "router,10.0.0.0/8,lab\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with patch(
                    "whoisip.make_proxy_request",
                    return_value=[
                        {
                            "status": "success",
                            "as": "AS15169 Google LLC",
                            "countryCode": "US",
                            "region": "CA",
                        }
                    ],
                ) as request:
                    with contextlib.redirect_stdout(stdout):
                        with contextlib.redirect_stderr(stderr):
                            whoisip.process_multiline(
                                {},
                                database,
                                annotation_header="Site",
                            )

        self.assertEqual(
            json.loads(request.call_args.kwargs["body"]),
            ["8.8.8.8"],
        )
        self.assertIn(
            "[10.1.1.1] as:None,country:rou,host:router,Site:lab",
            stdout.getvalue(),
        )
        self.assertEqual(
            stderr.getvalue().count(
                "Warning: skipped 2 rows with invalid CIDRs."
            ),
            1,
        )
        self.assertNotIn("invalid CIDR 'not-a-cidr'", stderr.getvalue())
        self.assertNotIn("invalid CIDR 'still-not-a-cidr'", stderr.getvalue())
        self.assertIn("{}:4: invalid CSV row".format(database), stderr.getvalue())

    def test_uses_ipaddress_header_and_appends_selected_metadata(self):
        input_text = "hop 1 10.1.1.1"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "name, interface , IpAddress , Department\n"
                "router,if0,10.0.0.0/8,lab\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with contextlib.redirect_stdout(stdout):
                    with contextlib.redirect_stderr(stderr):
                        whoisip.process_multiline(
                            {},
                            database,
                            annotation_header=" department ",
                        )

        self.assertIn(
            "[10.1.1.1] as:None,country:rou,host:router,Department:lab",
            stdout.getvalue(),
        )
        self.assertEqual(stderr.getvalue(), "")

    def test_reads_database_once_for_multiple_addresses(self):
        input_text = "hop 1 10.1.1.1 10.2.2.2"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "intdb"
            database.write_text(
                "private,10.0.0.0/8,if0\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            database_reads = []
            real_open = open

            def count_database_reads(path, *args, **kwargs):
                if Path(path) == database:
                    database_reads.append(Path(path))
                return real_open(path, *args, **kwargs)

            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with patch("builtins.open", side_effect=count_database_reads):
                    with contextlib.redirect_stdout(stdout):
                        with contextlib.redirect_stderr(stderr):
                            whoisip.process_multiline({}, database)

        self.assertEqual(len(database_reads), 1)
        self.assertIn("[10.1.1.1] as:None,country:pri,host:private", stdout.getvalue())
        self.assertIn("[10.2.2.2] as:None,country:pri,host:private", stdout.getvalue())
        self.assertEqual(stderr.getvalue(), "")

    def test_annotates_all_addresses_and_looks_up_only_public_addresses(self):
        input_text = (
            "hop 1 8.8.8.8 fe80::1%eth0 8.8.8.8\n"
            "hop 2 1.1.1.1 192.0.2.5"
        )
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "intdb"
            database.write_text(
                "router6,fe80::/10,if6\n"
                "lab4,192.0.2.0/24,if4\n",
                encoding="utf-8",
            )
            response = [
                {
                    "status": "success",
                    "as": "AS15169 Google LLC",
                    "countryCode": "US",
                    "region": "CA",
                },
                {
                    "status": "success",
                    "as": "AS13335 Cloudflare",
                    "countryCode": "AU",
                    "region": "NSW",
                },
            ]
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with patch(
                    "whoisip.make_proxy_request",
                    return_value=response,
                ) as request:
                    with contextlib.redirect_stdout(stdout):
                        with contextlib.redirect_stderr(stderr):
                            whoisip.process_multiline({}, database)

        request_body = request.call_args.kwargs["body"]
        self.assertEqual(
            request_body,
            '["8.8.8.8", "1.1.1.1"]',
        )
        output = stdout.getvalue()
        self.assertEqual(output.count("hop 1"), 1)
        self.assertIn(
            "[8.8.8.8] as:AS15169 Google LLC,country:US,region:CA",
            output,
        )
        self.assertIn(
            "[fe80::1] as:None,country:rou,host:router6",
            output,
        )
        self.assertIn(
            "[192.0.2.5] as:None,country:lab,host:lab4",
            output,
        )
        self.assertEqual(stderr.getvalue(), "")

    def test_failed_public_lookups_are_aggregated_and_leave_trace_unannotated(self):
        input_text = "hop 1 8.8.4.4"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "intdb"
            database.write_text("", encoding="utf-8")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with patch(
                "whoisip.get_multiline_input",
                return_value=input_text,
            ):
                with patch(
                    "whoisip.make_proxy_request",
                    return_value=[
                        {"status": "fail", "message": "reserved range"}
                    ],
                ):
                    with contextlib.redirect_stdout(stdout):
                        with contextlib.redirect_stderr(stderr):
                            whoisip.process_multiline({}, database)

        self.assertIn("hop 1 8.8.4.4\n", stdout.getvalue())
        self.assertIn("1 public IP lookup failed", stderr.getvalue())
        self.assertNotIn("reserved range", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

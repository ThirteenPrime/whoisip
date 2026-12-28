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


class DatabaseTests(unittest.TestCase):
    def test_loads_header_columns_and_matches_most_specific_cidr(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Node,IP_address,NodeIntShort,ABCountryLink,Interface\n"
                "wide-v4,10.0.0.0/8,if0,US,eth0\n"
                "narrow-v4,10.2.0.0/16,if1,US,eth1\n"
                "wide-v6,2001:db8::/32,if2,US,eth2\n"
                "exact-v6,2001:db8:1::1/128,if4,US,eth4\n",
                encoding="utf-8",
            )

            records, warnings = whoisip.load_interface_database(database)

        self.assertEqual(warnings, [])
        self.assertEqual(len(records), 4)
        self.assertEqual(records[0]["columns"]["Interface"], "eth0")
        self.assertEqual(
            whoisip.find_local_record("10.2.3.4", records)["columns"]["Node"],
            "narrow-v4",
        )
        self.assertEqual(
            whoisip.find_local_record("2001:db8:1::2", records)["columns"]["Node"],
            "wide-v6",
        )
        self.assertEqual(
            whoisip.find_local_record("2001:db8:1::1", records)["columns"]["Node"],
            "exact-v6",
        )

    def test_legacy_headerless_database_and_findipadlist(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "intdb"
            database.write_text(
                "wide-v4,10.0.0.0/8,if0\n"
                "narrow-v4,10.2.0.0/16,if1\n"
                "v6,2001:db8::/32,if2\n",
                encoding="utf-8",
            )

            self.assertEqual(
                whoisip.findipadlist("10.2.3.4", database),
                ["narrow-v4,10.2.0.0/16,if1"],
            )
            self.assertEqual(
                whoisip.findipadlist("2001:db8::5", database),
                ["v6,2001:db8::/32,if2"],
            )

    def test_exact_host_address_beats_first_overlapping_row(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Node,IP_address,NodeIntShort\n"
                "first,1.1.1.1/30,one\n"
                "second,1.1.1.2/30,two\n",
                encoding="utf-8",
            )

            records, _ = whoisip.load_interface_database(database)

        self.assertEqual(
            whoisip.find_local_record("1.1.1.2", records)["columns"]["Node"],
            "second",
        )
        self.assertEqual(
            whoisip.find_local_record("1.1.1.3", records)["columns"]["Node"],
            "first",
        )

    def test_skips_invalid_cidrs_and_reports_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Name,IPAddress\nbroken,not-a-cidr\nrouter,10.0.0.0/8\n",
                encoding="utf-8",
            )

            records, warnings = whoisip.load_interface_database(database)

        self.assertEqual(len(records), 1)
        self.assertEqual(
            warnings,
            [f"{database}: skipped 1 rows with invalid CIDRs"],
        )


class AnnotationTests(unittest.TestCase):
    def test_local_values_override_location_values(self):
        location = {
            "as": "AS1 Public",
            "countryCode": "US",
            "region": "VA",
        }
        record = {
            "columns": {
                "Node": "rtr-core0",
                "IP_address": "10.0.0.0/8",
                "NodeIntShort": "r1",
                "ABCountryLink": "GB-XX",
                "as": "AS2 Local",
                "region": "LDN",
            }
        }

        merged = whoisip.merge_annotation_info(location, record)

        self.assertEqual(merged["as"], "AS2 Local")
        self.assertEqual(merged["country"], "GB")
        self.assertEqual(merged["region"], "LDN")
        self.assertEqual(merged["host"], "rtr-core0")
        self.assertEqual(
            whoisip.format_annotation(location, record),
            "as:AS2 Local,country:GB,host:rtr-core0,short:r1",
        )

    def test_location_only_annotation(self):
        location = {
            "as": "AS15169 Google LLC",
            "countryCode": "US",
            "region": "CA",
        }
        self.assertEqual(
            whoisip.format_annotation(location),
            "as:AS15169 Google LLC,country:US,region:CA",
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
            locations, failures = whoisip.lookup_locations(addresses, {})

        self.assertEqual(len(locations), 101)
        self.assertEqual(failures, 0)
        self.assertEqual(
            [len(json.loads(call.kwargs["body"])) for call in request.call_args_list],
            [100, 1],
        )


class ProcessMultilineTests(unittest.TestCase):
    def run_multiline(self, input_text, database, responses=None):
        records, warnings = whoisip.load_interface_database(database)
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch("whoisip.get_multiline_input", return_value=input_text):
            with patch(
                "whoisip.make_proxy_request",
                return_value=responses or [],
            ) as request:
                with contextlib.redirect_stdout(stdout):
                    with contextlib.redirect_stderr(stderr):
                        whoisip.process_multiline(None, {}, records)
        return stdout.getvalue(), stderr.getvalue(), request, warnings

    def test_annotates_ipv4_ipv6_and_queries_only_public_once(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Node,IP_address,NodeIntShort,Interface\n"
                "lab4,10.0.0.0/8,r1,eth0\n"
                "router6,2001:db8::/32,r6,eth1\n",
                encoding="utf-8",
            )
            responses = [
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
            output, stderr, request, _ = self.run_multiline(
                "hop 1 8.8.8.8 2001:db8::1\n"
                "hop 2 10.1.2.3 fe80::1%eth0\n"
                "hop 3 1.1.1.1\n",
                database,
                responses,
            )

        self.assertEqual(
            request.call_args.kwargs["body"],
            '["8.8.8.8", "1.1.1.1"]',
        )
        self.assertEqual(request.call_count, 1)
        self.assertIn(
            "[8.8.8.8] as:AS15169 Google LLC,country:US,region:CA",
            output,
        )
        self.assertIn(
            "hop 3 1.1.1.1 -> as:AS13335 Cloudflare,country:AU,region:NSW",
            output,
        )
        self.assertIn(
            "[2001:db8::1] country:ro,host:router6,short:r6,interface:eth1",
            output,
        )
        self.assertIn(
            "[10.1.2.3] country:la,host:lab4,short:r1,interface:eth0",
            output,
        )
        self.assertIn("Path:router6<>lab4", output)
        self.assertEqual(stderr, "")

    def test_public_local_match_merges_location_and_local_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "networks.csv"
            database.write_text(
                "Node,IP_address,ABCountryLink,as\n"
                "edge,8.8.8.0/24,GB,AS2 Local\n",
                encoding="utf-8",
            )
            output, _, _, _ = self.run_multiline(
                "hop 1 8.8.8.8\n",
                database,
                [
                    {
                        "status": "success",
                        "as": "AS15169 Google LLC",
                        "countryCode": "US",
                        "region": "CA",
                    }
                ],
            )

        self.assertIn(
            "hop 1 8.8.8.8 -> as:AS2 Local,country:GB,host:edge",
            output,
        )

    def test_failed_public_lookup_warns_and_leaves_line_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "empty.csv"
            database.write_text("Name,IP_address\n", encoding="utf-8")
            output, stderr, _, _ = self.run_multiline(
                "hop 1 8.8.4.4\n",
                database,
                [{"status": "fail", "message": "reserved range"}],
            )

        self.assertIn("hop 1 8.8.4.4\n", output)
        self.assertIn("1 public IP lookup failed", stderr)


class ProxyTests(unittest.TestCase):
    def test_proxy_is_disabled_by_default(self):
        args = whoisip.build_parser().parse_args(["8.8.8.8"])
        self.assertFalse(args.proxy)
        with patch("builtins.input") as prompt:
            options = whoisip.get_proxy_options(
                args.proxy, args.proxy_host, args.proxy_port
            )
        self.assertEqual(
            options,
            {
                "proxy_host": None,
                "proxy_port": None,
                "proxy_user": None,
                "proxy_pass": None,
            },
        )
        prompt.assert_not_called()

    def test_proxy_enabled_prompts_for_credentials(self):
        with patch.dict(
            "os.environ",
            {"USERNAME": "alice"},
            clear=True,
        ):
            with patch("whoisip.getpass", return_value="secret"):
                with contextlib.redirect_stdout(io.StringIO()):
                    options = whoisip.get_proxy_options(
                        True, "proxy.test", 8080
                    )

        self.assertEqual(options["proxy_host"], "proxy.test")
        self.assertEqual(options["proxy_port"], 8080)
        self.assertEqual(options["proxy_user"], "alice")
        self.assertEqual(options["proxy_pass"], "secret")


if __name__ == "__main__":
    unittest.main()

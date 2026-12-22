import json
import unittest

from helper import LICENSE, SourceProblem, archive, lines
import readers


class V2fly(unittest.TestCase):
    PACK = {"LICENSE": LICENSE, "other/x": "no\n",
            "data/tv": "# comment\ntv.example # why\nfull:www.tv.example\ndomain:tv2.example\nregexp:^tv\\d+\\.example$\nkeyword:tv\ninclude:films\n"
                       "ads.tv.example @ads\nstat.tv.example @telemetry\ntv.cn.example @cn\ntv.example.cn @!cn\ntv\n",
            "data/films": "films.example\npromo.films.example @ads\ninclude:tv\n"}

    def files(self):
        return readers.unpack(archive(self.PACK), "data")

    def test_only_names_of_the_list_itself(self):
        names, refused = readers.read_v2fly(self.files(), "data", "tv")
        self.assertEqual(names, ["tv.example", "www.tv.example", "tv2.example", "tv.example.cn"])
        self.assertEqual(refused, [])

    def test_the_tree_follows_includes_and_survives_a_circle(self):
        names, _ = readers.read_v2fly_tree(self.files(), "data", "tv")
        self.assertIn("films.example", names)
        self.assertIn("promo.films.example", names)

    def test_only_the_wanted_folder_and_the_top_files_are_read(self):
        self.assertEqual(sorted(self.files()), ["LICENSE", "data/films", "data/tv"])

    def test_not_an_archive_and_a_missing_list(self):
        with self.assertRaises(SourceProblem):
            readers.unpack(b"<html>", "data")
        with self.assertRaises(SourceProblem):
            readers.read_v2fly(self.files(), "data", "nothing")

    def test_an_archive_that_unpacks_to_too_much(self):
        old, readers.MAX_UNPACKED = readers.MAX_UNPACKED, 100
        self.addCleanup(setattr, readers, "MAX_UNPACKED", old)
        with self.assertRaisesRegex(SourceProblem, "too-big"):
            self.files()


class Files(unittest.TestCase):
    def test_amazon_gives_one_service(self):
        data = json.dumps({"prefixes": [{"ip_prefix": "198.51.100.0/24", "service": "CLOUDFRONT"}, {"ip_prefix": "203.0.113.0/24", "service": "EC2"}],
                           "ipv6_prefixes": [{"ipv6_prefix": "2001:db8::/32", "service": "CLOUDFRONT"}]}).encode()
        self.assertEqual(readers.parse_input(data, "aws", "CLOUDFRONT")[0], ["198.51.100.0/24", "2001:db8::/32"])
        with self.assertRaisesRegex(SourceProblem, "empty"):
            readers.parse_input(data, "aws", "NOTHING")
        with self.assertRaisesRegex(SourceProblem, "bad-format"):
            readers.parse_input(b"{}", "aws", "CLOUDFRONT")

    def test_the_first_column_of_a_table(self):
        self.assertEqual(readers.parse_input(b"198.51.100.0/24,NL,,Town,\n2001:db8::/32,NL,,Town,\n", "csv")[0], ["198.51.100.0/24", "2001:db8::/32"])

    def test_a_page_instead_of_a_list(self):
        for body in (b"<!DOCTYPE html><p>a.example", b"\x00\x01", b"not a list at all\nreally\n", b""):
            with self.assertRaises(SourceProblem):
                readers.parse_input(body, "names")

    def test_a_few_bad_lines_are_left_out(self):
        good = [f"n{i}.example" for i in range(9)]
        self.assertEqual(readers.parse_input(lines(*good, "bad line"), "names"), (good, ["bad line"]))


if __name__ == "__main__":
    unittest.main()

import unittest
from xml.etree import ElementTree as ET
import powertech_stock as pt
import stock_review as review


class TestReview(unittest.TestCase):
    def test_difference_is_not_missing_item_count(self):
        items = [dict(sku=sku,item_id=str(i)) for i,sku in enumerate(
            ("PT-55555", "55555-X3", "22222", "uuid", "44444", ""))]
        rows = {"55555":{}, "22222":{}}
        missing, extra = review.reconciliation(items, rows, [items[0],items[3]], pt.LABEL)
        self.assertEqual(set(missing), {"1","2"})
        self.assertEqual(extra, ["3"])

    def test_product_identifiers_only(self):
        node=ET.fromstring("""<Item><ProductListingDetails><UPC>012345678901</UPC></ProductListingDetails>
            <ItemSpecifics><NameValueList><Name>EAN</Name><Value>0012345678901</Value></NameValueList>
            <NameValueList><Name>MPN</Name><Value>Unit-8</Value></NameValueList></ItemSpecifics>
            <StartPrice>0.1</StartPrice></Item>""")
        self.assertEqual(review.identifiers(node), (["00012345678901"],["Unit-8"]))
        self.assertFalse(review._plain("https://example.invalid/?password=test"))

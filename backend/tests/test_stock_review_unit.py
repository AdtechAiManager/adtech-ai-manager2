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


def sample(key):
    code = review.BY_ID[key]
    keys, gtin, alias, model, lot = review.RULES[code]
    title = {"18058":"HP 301 Cartuccia CH562EE a colori", "50076":"Kingston 256 GB DTXG2/256GB",
             "49855":"Duo 256 GB", "44790":"EN80.B Nera", "46949":"EN80.CW Crema"}.get(code,model)
    label = ("PT-" if code in {"50404","50496"} else "")+code+(("-X"+str(lot)) if lot>1 else "")
    return (dict(sku=label,item_id=key,tracking="ItemID",quantity=2,ean="",lot_size=lot,
                 blocked_reason="Lotto da verificare" if lot>1 else "", offer_id="",
                 title=title,detail=dict(lot=lot,parts=[model], codes=[alias or gtin])),
            {code:dict(name=model,mpn=model,ean=gtin,stock=13)})


class TestVerifiedStock(unittest.TestCase):
    def test_scoped_gtin_exception_and_hold(self):
        item, rows = sample("257868411754")
        match, _ = pt.plan(rows,[item],[],[])
        self.assertEqual(match[0]["target"],5)
        for override in ({"sku":"43925"}, {"tracking":"SKU"}, {"title":"DeLonghi EN80.CW"},
                         {"item_id":"666"}, {"blocked_reason":"variant"}, {"detail":None},
                         {"ean":"8710103887119"}, {"offer_id":"other"}):
            self.assertFalse(pt.plan(rows,[dict(item,**override)],[],[])[0])
        rows["44790"]["ean"]="10000000000001"
        self.assertFalse(pt.plan(rows,[item],[],[])[0])

    def test_all_pairs_verified_and_no_double_count(self):
        for sku,(p,s) in pt.active_ebay.PAIRS.items():
            first,rows=sample(p)
            second,_=sample(s)
            for stock in (0,1,4,8):
                rows[sku]["stock"]=stock
                match, _=pt.plan(rows,[second,first],[],[])
                self.assertEqual({r["item_id"]:r["target"] for r in match},{p:min(stock,5),s:0})
            self.assertFalse(pt.plan(rows,[first],[],[])[0])
            self.assertFalse(pt.plan(rows,[second,dict(first,blocked_reason="blocked")],[],[])[0])
            self.assertFalse(pt.plan(rows,[second,first,dict(first,item_id="12")],[],[])[0])

    def test_only_confirmed_packs_get_complete_lots(self):
        for key,(sku,count) in pt.PACKS.items():
            item,rows=sample(key)
            rows[sku]["stock"]=count*3-1
            self.assertEqual(pt.plan(rows,[item],[],[])[0][0]["target"],2)
            self.assertFalse(pt.plan(rows,[dict(item,lot_size=count-1)],[],[])[0])
            self.assertFalse(pt.plan(rows,[dict(item,blocked_reason="variant")],[],[])[0])
            item["detail"]["lot"]=count+1
            self.assertFalse(pt.plan(rows,[item],[],[])[0])

    def test_suspended_model_weight_or_cartridge_never_restock_on_a_conflict(self):
        for key,extra in (("257855344656","50Z1-SLVS26"),("257875248566","CH561EE"),("257850756451","")):
            item,rows=sample(key)
            item["detail"]["parts"].append(extra)
            match,_=pt.plan(rows,[item],[],[])
            self.assertEqual(match[0]["target"],0)
            self.assertTrue(match[0]["hold"])
            if key=="257850756451":
                rows["50496"]["weight"]="20,000000"
            item["detail"]["parts"].pop()
            self.assertEqual(pt.plan(rows,[item],[],[])[0][0]["target"],5)

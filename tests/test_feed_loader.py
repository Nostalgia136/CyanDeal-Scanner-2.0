import json, tempfile, unittest
from pathlib import Path
from feed_loader import load_feed

class FeedLoaderTests(unittest.TestCase):
    def test_json_loads_valid_products(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'feed.json'
            p.write_text(json.dumps({'shopee':[{'product_id':'1','title':'A','url':'https://x.test/a','price':12000}]}))
            self.assertEqual(load_feed(p,['shopee'])['shopee'][0].price,12000)

    def test_csv_loads_marketplace_column(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'feed.csv'
            p.write_text('marketplace,product_id,title,url,price\nlazada,2,B,https://x.test/b,25000\n',encoding='utf-8')
            self.assertEqual(load_feed(p,['lazada'])['lazada'][0].product_id,'2')

    def test_duplicate_ids_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'feed.json'
            row={'product_id':'1','title':'A','url':'https://x.test','price':10}
            p.write_text(json.dumps({'shopee':[row,row]}))
            with self.assertRaisesRegex(ValueError,'trùng'):
                load_feed(p,['shopee'])

    def test_invalid_url_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'feed.json'
            p.write_text(json.dumps({'shopee':[{'product_id':'1','title':'A','url':'javascript:bad','price':10}]}))
            with self.assertRaisesRegex(ValueError,'URL'):
                load_feed(p,['shopee'])

if __name__ == '__main__': unittest.main()

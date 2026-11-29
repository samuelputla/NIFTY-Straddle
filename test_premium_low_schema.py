import unittest
from measurement_log import EvidenceWriter
from option_observations import HIGH_HEADERS


class Sheet:
    title='Option Premium Highs'
    def __init__(self,headers):self.rows=[list(headers),['original-event','2026-11-23']];self.col_count=len(headers);self.updates=[]
    def get_all_values(self):return self.rows
    def resize(self,cols):self.col_count=cols
    def update(self,**kwargs):self.updates.append(kwargs)


class Book:
    def __init__(self,sheet):self.ws=sheet
    def worksheets(self):return [self.ws]


class LowSchemaTests(unittest.TestCase):
    def test_only_append_columns_to_known_legacy_header(self):
        sheet=Sheet(HIGH_HEADERS[:33]);before=sheet.rows[1].copy()
        _,rows=EvidenceWriter(Book(sheet)).sheet(sheet.title,HIGH_HEADERS)
        self.assertEqual(sheet.col_count,40)
        self.assertEqual(rows[0],HIGH_HEADERS)
        self.assertEqual(rows[1],before)
        self.assertEqual(sheet.updates[0]['range_name'],'A1')

    def test_unknown_schema_is_not_overwritten(self):
        sheet=Sheet(['wrong']*33)
        with self.assertRaises(RuntimeError):EvidenceWriter(Book(sheet)).sheet(sheet.title,HIGH_HEADERS)
        self.assertEqual(sheet.updates,[])

    def test_existing_new_header_needs_no_repeated_migration(self):
        sheet=Sheet(HIGH_HEADERS)
        EvidenceWriter(Book(sheet)).sheet(sheet.title,HIGH_HEADERS)
        self.assertEqual(sheet.updates,[])


if __name__=='__main__':unittest.main()

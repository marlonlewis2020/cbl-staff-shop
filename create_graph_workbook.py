"""Create the flat Excel Table required by the initial Graph connector."""
import json
from pathlib import Path
from openpyxl import Workbook
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.utils import get_column_letter
root=Path(__file__).parent
columns=json.loads((root/'data/graph_columns.json').read_text())
book=Workbook();sheet=book.active;sheet.title='Purchase Lines';sheet.append(columns)
# Include a blank seed row for reliable Excel Table creation; ignore it in reporting.
sheet.append([None]*len(columns))
table=Table(displayName='EmployeePurchases',ref=f'A1:{get_column_letter(len(columns))}2');table.tableStyleInfo=TableStyleInfo(name='TableStyleMedium4',showRowStripes=True);sheet.add_table(table);sheet.freeze_panes='A2'
book.save(root/'SharePoint_Order_Log.xlsx')
print('Created SharePoint_Order_Log.xlsx. Upload to SharePoint and configure the drive/item IDs.')

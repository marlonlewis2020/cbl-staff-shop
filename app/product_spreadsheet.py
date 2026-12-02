import hashlib
import json
from decimal import Decimal, InvalidOperation
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.datavalidation import DataValidation

from .domain import pack_prices, product_category
from .reporting import format_sheets, workbook_stream

FIELDS = {
    'Material code': 'sku', 'Description': 'name', 'Category': 'category',
    'Family': 'family', 'Product group name': 'group_name', 'Flavour': 'flavour',
    'Size / pack': 'size_pack', 'Units per pack': 'pack_quantity',
    'Pack price (JMD)': 'pack_price', 'Bottle price (JMD)': 'bottle_price',
    'Product image': 'image', 'Image source': 'image_source', 'Image note': 'image_note',
    'Inactive': 'inactive',
}
BASELINE = '_Original'
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_EXPANDED_BYTES = 30 * 1024 * 1024
MAX_ROWS = 5000


def product_values(product, inactive):
    prices = pack_prices(product['prices'])
    values = {
        'sku': product['sku'], 'name': product['name'], 'category': product_category(product),
        'family': product.get('family') or '', 'group_name': product.get('group_name') or '',
        'flavour': product.get('flavour') or '', 'size_pack': product.get('size_pack') or '',
        'pack_quantity': product.get('pack_quantity'), 'pack_price': prices.get('Pack'),
        'bottle_price': prices.get('Bottle'), 'image': product.get('image') or '',
        'image_source': product.get('image_source') or '', 'image_note': product.get('image_note') or '',
        'inactive': bool(inactive),
    }
    return {key: value.strip() if isinstance(value, str) else value for key, value in values.items()}


def fingerprint(payload, inactive):
    return hashlib.sha256(json.dumps([payload, bool(inactive)], sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def export_products(records):
    book = Workbook()
    sheet = book.active
    sheet.title = 'Products'
    sheet.append([*FIELDS, BASELINE])
    for product, inactive in sorted(records, key=lambda x: (x[0]['name'].casefold(), x[0]['sku'])):
        values = product_values(product, inactive)
        row = []
        for field in FIELDS.values():
            value = values[field]
            if field in ('pack_price', 'bottle_price') and value is not None:
                value = value / 100
            elif field == 'inactive':
                value = 'Yes' if value else 'No'
            row.append(value)
        baseline = json.dumps({'values': values, 'fingerprint': fingerprint(product, inactive)}, separators=(',', ':'))
        sheet.append([*row, baseline])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = 's'
    format_sheets({'Products': sheet})
    sheet.column_dimensions['O'].hidden = True
    status = DataValidation(type='list', formula1='"Yes,No"')
    status.error = 'Choose Yes or No.'
    status.errorTitle = 'Invalid status'
    status.showErrorMessage = True
    sheet.add_data_validation(status)
    status.add(f'N2:N{MAX_ROWS + 1}')
    return workbook_stream(book)


def decimal_value(value, field):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError(f'{field} must be a number.')
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f'{field} must be a number.') from None
    if not number.is_finite() or number <= 0:
        raise ValueError(f'{field} must be greater than zero.')
    if field == 'Units per pack':
        if number != number.to_integral_value() or number > 100000:
            raise ValueError('Units per pack must be a whole number from 1 to 100000.')
        return int(number)
    cents = number * 100
    if cents != cents.to_integral_value() or cents > 9007199254740991:
        raise ValueError(f'{field} must have at most two decimal places and be within the supported range.')
    return int(cents)


def parse_products(content):
    if not content or len(content) > MAX_FILE_BYTES:
        raise ValueError('Choose an Excel file no larger than 5 MB.')
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 1000 or sum(entry.file_size for entry in entries) > MAX_EXPANDED_BYTES:
                raise ValueError('The expanded workbook is too large.')
        book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
        try:
            if 'Products' not in book.sheetnames:
                raise ValueError('The workbook must contain a Products sheet downloaded from the shop.')
            sheet = book['Products']
            if sheet.max_column and sheet.max_column > 30:
                raise ValueError('The Products sheet has too many columns.')
            rows = sheet.iter_rows()
            header = next(rows, None)
            if not header:
                raise ValueError('The Products sheet is empty.')
            headers = [cell.value for cell in header]
            required = [*FIELDS, BASELINE]
            if any(headers.count(name) != 1 for name in required):
                raise ValueError('The Products sheet is missing or duplicates a required column. Download a fresh workbook.')
            positions = {name: headers.index(name) for name in required}
            result = []
            seen = set()
            for row_number, cells in enumerate(rows, 2):
                if row_number > MAX_ROWS + 1:
                    raise ValueError(f'The workbook may contain at most {MAX_ROWS} product rows.')
                if all(cell.value is None for cell in cells):
                    continue
                try:
                    selected = {name: cells[index] for name, index in positions.items()}
                    if any(cell.data_type == 'f' for cell in selected.values()):
                        raise ValueError('Formulas are not allowed in product fields.')
                    values = {}
                    for column, field in FIELDS.items():
                        value = selected[column].value
                        if field in ('pack_price', 'bottle_price', 'pack_quantity'):
                            values[field] = decimal_value(value, column)
                        elif field == 'inactive':
                            if not isinstance(value, str) or value.strip().casefold() not in ('yes', 'no'):
                                raise ValueError('Inactive must be Yes or No.')
                            values[field] = value.strip().casefold() == 'yes'
                        else:
                            if value is not None and not isinstance(value, str):
                                raise ValueError(f'{column} must be text.')
                            values[field] = (value or '').strip()
                    sku = values['sku']
                    if not sku:
                        raise ValueError('Material code is required.')
                    if len(sku) > 40 or not sku.replace('-', '').isalnum():
                        raise ValueError('Material code must be at most 40 letters, numbers or hyphens.')
                    if not values['name'] or len(values['name']) > 200:
                        raise ValueError('Description is required and must be at most 200 characters.')
                    if not values['pack_price'] and not values['bottle_price']:
                        raise ValueError('Enter a Pack or Bottle price.')
                    for field, column, limit in [('category', 'Category', 50), ('family', 'Family', 100),
                                                  ('group_name', 'Product group name', 200), ('flavour', 'Flavour', 100),
                                                  ('size_pack', 'Size / pack', 100), ('image_source', 'Image source', 2000),
                                                  ('image_note', 'Image note', 500)]:
                        if len(values[field]) > limit or (field == 'category' and not values[field]):
                            raise ValueError(f'{column} must be at most {limit} characters' + (' and cannot be blank.' if field == 'category' else '.'))
                    if sku in seen:
                        raise ValueError('Material code appears more than once.')
                    seen.add(sku)
                    baseline_text = selected[BASELINE].value
                    baseline = None
                    if baseline_text:
                        try:
                            baseline = json.loads(baseline_text)
                        except (ValueError, TypeError):
                            raise ValueError('The original row information is invalid. Download a fresh workbook.') from None
                        if not isinstance(baseline, dict) or not isinstance(baseline.get('values'), dict) or set(baseline['values']) != set(FIELDS.values()) or not isinstance(baseline.get('fingerprint'), str):
                            raise ValueError('The original row information is invalid. Download a fresh workbook.')
                    result.append((row_number, values, baseline))
                except (ValueError, TypeError, KeyError) as error:
                    raise ValueError(f'Row {row_number}: {error}') from None
            return result
        finally:
            book.close()
    except (BadZipFile, InvalidFileException, ParseError, KeyError, OSError) as error:
        raise ValueError('The file is not a valid Excel workbook.') from error

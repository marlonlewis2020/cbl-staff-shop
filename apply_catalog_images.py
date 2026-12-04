"""Apply bundled PCJ images to an existing database while preserving custom images/prices."""
import os,json
from pathlib import Path
from datetime import datetime,timezone
from dotenv import load_dotenv
from app.database import connect, database_path, external
root=Path(__file__).parent;load_dotenv(root/'.env')
path=database_path(os.getenv('DATABASE_PATH','instance/orders.sqlite'),root)
if not external(path) and not Path(path).exists():raise SystemExit('No database yet. New installations automatically use the current image mappings.')
updated=skipped=0
with connect(path) as db:
    db.execute('BEGIN IMMEDIATE')
    for mapping in json.loads((root/'data/pcj_image_mappings.json').read_text()):
        row=db.execute('SELECT payload FROM products WHERE sku=?',(mapping['sku'],)).fetchone()
        if not row:continue
        item=json.loads(row[0])
        if item.get('image','') not in ['',mapping['previous_image'],mapping['image']]:skipped+=1;continue
        for key in ['image','image_source','image_note']:item[key]=mapping[key]
        item['image_origin']='supplied_pcj_portfolio';item['image_source_page']=mapping['page']
        db.execute('UPDATE products SET payload=? WHERE sku=?',(json.dumps(item),mapping['sku']));updated+=1
    db.execute('INSERT INTO audit VALUES(?,?,?,?)',(datetime.now(timezone.utc).isoformat(),'deployment','apply_pcj_images',json.dumps({'updated':updated,'custom_images_skipped':skipped})))
print(f'Updated {updated} image mappings; preserved {skipped} custom images. Prices and order records unchanged.')

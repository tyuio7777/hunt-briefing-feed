"""Validate and stage an atomic loadout release; never writes outside reference/loadout.
Usage: python reference/scripts/publish_loadout.py --catalog path --rules path --sequence N [--output reference/loadout/v1]
Commit ALL staged snapshot/manifest files in one Git commit. Keep the previous snapshots.
"""
import argparse,hashlib,json,datetime,re
from pathlib import Path
from urllib.parse import urlparse
DOMAINS=('weapons','ammo','gear','traits','skins','images')
def encode(x):return (json.dumps(x,ensure_ascii=False,separators=(',',':'))+'\n').encode()
def validate_fields(values):
 for key,value in values.items():
  if value is None:continue
  if key in ('customAmmoIds','equipmentIds'):
   assert isinstance(value,list) and all(isinstance(x,str) and re.fullmatch('[a-z][a-z0-9-]{0,119}',x) for x in value)
  if key in ('capacity','reserveAmmo','packCount','slots','ammoSlotCount','costPoints'):
   assert type(value) is int and 0<=value<=10000
  if key=='falloffCurve':
   assert isinstance(value,list) and 2<=len(value)<=32
   for i,p in enumerate(value):
    assert isinstance(p,list) and len(p)==2 and all(type(v) in (int,float) for v in p) and 0<=p[0]<1e12 and 0<=p[1]<=1
    if i:assert p[0]>value[i-1][0] and p[1]<=value[i-1][1]
  if key=='secondaryStats':
   assert isinstance(value,dict) and all(v is None or type(v) in (int,float) and 0<=v<1e12 for v in value.values())
  if key=='effectStructured':
   assert isinstance(value,dict) and isinstance(value.get('effects'),list) and len(value['effects'])<=100
   for effect in value['effects']:validate_effect(effect)
def validate_effect(effect):
 assert isinstance(effect,dict)
 for key,value in effect.items():
  if key in ('targetIds','traitIds','requiresTraitIds'):
   assert isinstance(value,list) and all(isinstance(x,str) and re.fullmatch('[a-z][a-z0-9-]{0,119}',x) for x in value)
  if key=='value':assert type(value) in (int,float) and abs(value)<=10000
  if key=='overrides':
   assert isinstance(value,list) and len(value)<=100
   for row in value:
    assert isinstance(row,dict) and 'overrides' not in row
    validate_effect(row)
def validate_reference_images(manifest, ids):
    if not isinstance(manifest, dict) or type(manifest.get('schemaVersion')) is not int or manifest['schemaVersion'] != 1 or manifest.get('mode') != 'public-reference-links':
        raise ValueError('Unsupported referenceImages manifest')
    assets, items = manifest.get('assets'), manifest.get('items')
    if not isinstance(assets, dict) or not isinstance(items, dict) or len(assets) > 5000 or len(items) > len(ids):
        raise ValueError('Invalid referenceImages maps')
    try:
        datetime.date.fromisoformat(manifest['observedAt'])
    except (KeyError, TypeError, ValueError):
        raise ValueError('Invalid referenceImages observation date') from None

    metadata = {'url', 'available', 'byteSize', 'width', 'height', 'sha256', 'mimeType', 'licenseStatus', 'redistributionApproved', 'observedAt'}
    for key, asset in assets.items():
        if not re.fullmatch(r'ref-[0-9a-f]{16}', key) or key in ids or not isinstance(asset, dict):
            raise ValueError(f'Invalid external reference image ID: {key}')
        expected_url = 'https://bayouindex.com/icons/' + key[4:] + '.webp'
        if asset.get('url') != expected_url or asset.get('mimeType') != 'image/webp' or asset.get('available') is not True:
            raise ValueError(f'Invalid external WebP reference: {key}')
        if asset.get('licenseStatus') != 'unverified' or asset.get('redistributionApproved') is not False or set(asset) - metadata:
            raise ValueError(f'Invalid external-only image metadata: {key}')
        if not all(type(asset.get(k)) is int and 0 < asset[k] <= 4096 for k in ('width', 'height')):
            raise ValueError(f'Invalid external image dimensions: {key}')
        if type(asset.get('byteSize')) is not int or asset['byteSize'] <= 0 or not isinstance(asset.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', asset['sha256']):
            raise ValueError(f'Invalid external image byte metadata: {key}')

    source_domains = {'weapons': ('weapons',), 'ammo': ('weapons',), 'gear': ('gear',), 'traits': ('traits',), 'skins': ('weapons', 'gear', 'traits')}
    for key, item in items.items():
        domain = ids[key][0] if key in ids else None
        if domain not in source_domains or not key.startswith(domain.rstrip('s') + '-') or not isinstance(item, dict):
            raise ValueError(f'Invalid referenceImages catalog ID: {key}')
        if not isinstance(item.get('assetId'), str) or item['assetId'] not in assets:
            raise ValueError(f'Unknown referenceImages asset for {key}')
        source = re.fullmatch(r'https://bayouindex\.com/(weapons|gear|traits)/[a-z0-9-]+/', str(item.get('sourceUrl', '')))
        if not source or source[1] not in source_domains[domain]:
            raise ValueError(f'Invalid referenceImages source page: {key}')

def validate(c,r):
 assert c['schemaVersion']=='1.0.0' and c['dataVersion']
 assert r['schemaVersion']==1 and r['weaponPositions']==2 and r['equipmentSlots']==8 and 1<=r['baseWeaponCapacity']<=10
 if 'minimumEditorVersion' in r:assert type(r['minimumEditorVersion']) is int and r['minimumEditorVersion']>=1
 ids={}
 for domain in DOMAINS:
  assert isinstance(c[domain],list) and len(c[domain])<=5000
  if domain in ('weapons','gear','traits'):assert len(c[domain])>0
  for i in c[domain]:
   assert re.fullmatch('[a-z][a-z0-9-]{0,119}',i['id']) and i['id'] not in ids
   ids[i['id']]=(domain,i);assert i['values']['nameEn'];validate_fields(i['values'])
   if 'dualWield' in i['values']:
    values = i['values']
    if domain != 'weapons' or type(values['dualWield']) is not bool:
     raise ValueError(f"{i['id']}.dualWield must be a weapon boolean")
    if values['dualWield'] and (values.get('weaponType') != 'Pistol' or values.get('slots') not in (1, 2)):
     raise ValueError(f"{i['id']}.dualWield requires a one- or two-slot pistol")
   for k,v in i['values'].items():
    if type(v) in (int,float):assert v>=0 and abs(v)<1e12
    if v is not None and k not in ('nameEn','nameKo'):
     review=i['fieldReviews'][k];assert review['status']=='verified' and review.get('evidenceId')
     u=urlparse(review['sourceUrl']);assert u.scheme=='https' and not u.username and u.hostname in ('bayouindex.com','www.huntshowdown.com','huntshowdown.com','store.steampowered.com','steamcommunity.com','github.com')
 for a in c['ammo']:
  assert a['values']['weaponId'] in ids and ids[a['values']['weaponId']][0]=='weapons'
 for w in c['weapons']:
  for aid in w['values'].get('customAmmoIds') or []:assert ids[aid][0]=='ammo' and ids[aid][1]['values']['weaponId']==w['id']
 for trait in c['traits']:
  for target in trait['values'].get('equipmentIds') or []:
   if target not in ids or ids[target][0] not in ('weapons', 'gear'):
    raise ValueError(f"{trait['id']}.equipmentIds refers to unknown equipment: {target}")
 if 'referenceImages' in c:
  validate_reference_images(c['referenceImages'],ids)
 return True
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--catalog',type=Path,required=True);p.add_argument('--rules',type=Path,required=True);p.add_argument('--sequence',type=int,required=True);p.add_argument('--output',type=Path,default=Path(__file__).resolve().parents[1]/'loadout/v1');a=p.parse_args()
 c=json.loads(a.catalog.read_text());r=json.loads(a.rules.read_text());validate(c,r)
 assert a.sequence>0
 active=a.output/'active.json'
 if active.exists():assert a.sequence>json.loads(active.read_text())['sequence'],'Sequence must increase'
 published=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')
 bundle={'schemaVersion':1,'sequence':a.sequence,'publishedAt':published,'catalog':c,'rules':r}
 data=encode(bundle);sha=hashlib.sha256(data).hexdigest();relative='snapshots/'+sha+'.json'
 dest=a.output/relative;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
 manifest={'schemaVersion':1,'sequence':a.sequence,'publishedAt':published,'path':relative,'sha256':sha}
 active.write_bytes(encode(manifest));print(json.dumps({'sha256':sha,'bytes':len(data),'sequence':a.sequence}))

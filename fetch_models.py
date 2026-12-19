import hashlib, pathlib, concurrent.futures, urllib.request, time
items = {
  'Mortal-S42-onnx':('2f7ad48bc29dadd9805b1897f3c5b97b76c0d41a','30381bf21389e2d25d3edf48fed11bf772336ef3daeee67d1bdae7fb9dd30cb4',['NOTICE','LICENSE.AGPL','model-identity.json']),
  'mahjong_soul_vision-onnx':('d1da028b53b97e309e67ddfed6e4b61e85603f65','07fd9d39409ff453d6ad06bc83be3f74aa359b24365f5cd70c839237c0fab239',['config.json','preprocessor_config.json'])}
def fetch(item):
    name, file = item
    rev,digest,_=items[name]
    path=pathlib.Path('assets',name,file)
    path.parent.mkdir(exist_ok=True,parents=True)
    if path.exists() and (file!='model.onnx' or hashlib.file_digest(path.open('rb'),'sha256').hexdigest()==digest): return
    part=path.with_suffix(path.suffix+'.part')
    for n in range(3):
        try:
            with urllib.request.urlopen(f'https://huggingface.co/xzhe121/{name}/resolve/{rev}/{file}',timeout=40) as r, part.open('wb') as out:
                while data:=r.read(262144):out.write(data)
            if file=='model.onnx' and hashlib.file_digest(part.open('rb'),'sha256').hexdigest()!=digest: raise ValueError('模型校验失败')
            part.replace(path)
            print(path,path.stat().st_size,flush=True)
            return
        except Exception as e:print(name,file,e,flush=True);time.sleep(1)
    raise RuntimeError(name+file)
if __name__=='__main__':
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(fetch,[(k,f) for k,v in items.items() for f in ['model.onnx','README.md','LICENSE',*v[2]]]))

from PIL import Image
from engine import ROOT
from analysis_board import scan

SAMPLE='1m 2m 3m 5m 6m 7m 2p 3p 4p 7s 8s 9s 1z 5z'.split()

def fixture(path,width=1920,bg='#215244'):
    im=Image.new('RGB',(width,width*9//16),bg)
    for i,name in enumerate(SAMPLE):
        tile=Image.open(ROOT/'third_party'/'vision'/'templates'/f'{name}.png')
        tile=tile.resize((round(width*0.047),round(width*0.079)))
        im.paste(tile,(round(width*(0.14+i*0.0492+0.02*(i==13))),round(width*0.471)))
    im.save(path)

if __name__=='__main__':
    for w,b in [(1280,'#354874'),(1920,'#215244'),(2560,'#493b52')]:
        path=f'dev/sample{w}.png'
        fixture(path,w,b)
        _,r=scan(path)
        print([(t['name'],t['vit'],t['low']) for t in r['hand']['tiles']])


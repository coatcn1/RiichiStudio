"""把已固定摘要的三麻 v4 权重导出为仅包含弃牌和动作相对分数的本地网络。"""
import sys,hashlib
from pathlib import Path
sys.path.insert(0,str(Path('dev/.export-libs').resolve()))
import torch
from torch.nn import functional as F

p=Path('dev/sanma-candidate.pth')
assert hashlib.sha256(p.read_bytes()).hexdigest()=='7b77cab4cd9782f48b0a8538b264840e5f5d20f9a8469914cdb52b7d0912f384'
state=torch.load(p,map_location='cpu',weights_only=True)
assert state['config']=={'control': {'version': 4}, 'resnet': {'conv_channels': 32, 'num_blocks': 2}}
w=state['mortal']
print(list(w)[-10:])
class Export(torch.nn.Module):
    def forward(self,x):
        def layer(prefix):
            return lambda key:w['encoder.net.'+prefix+'.'+key]
        def bn(x,p):
            t=layer(p)
            return F.mish(F.batch_norm(x,t('running_mean'),t('running_var'),t('weight'),t('bias'),eps=.001))
        def mlp(x,p):
            a,b=layer(p+'.0'),layer(p+'.2')
            return F.linear(F.mish(F.linear(x,a('weight'),a('bias'))),b('weight'),b('bias'))
        x=F.conv1d(x,layer('0')('weight'),padding=1)
        for block in ('1','2'):
            y=x
            for i in [0,3]:
                prefix=block+'.res_unit.'
                y=F.conv1d(bn(y,prefix+str(i)),layer(prefix+str(i+2))('weight'),padding=1)
            p=block+'.ca.shared_mlp'
            x=x+y*torch.sigmoid(mlp(y.mean(2),p)+mlp(y.amax(2),p)).unsqueeze(2)
        x=F.mish(F.conv1d(bn(x,'3'),layer('5')('weight'),layer('5')('bias'),padding=1))
        x=F.mish(F.linear(x.flatten(1),layer('8')('weight'),layer('8')('bias')))
        # 同一局面的公共价值项和均值不改变动作排序，合法动作在调用侧筛选。
        return F.linear(x,state['current_dqn']['net.weight'][1:],state['current_dqn']['net.bias'][1:])
torch.set_num_threads(1)
torch.manual_seed(123)
x=torch.rand(1,775,34)
model=Export().eval()
torch.onnx.export(model,(x,),'dev/sanma-v4.onnx',input_names=['obs'],output_names=['advantage'],dynamo=False,opset_version=17)
import numpy as np
np.savez('dev/three-compare.npz',x=x.numpy(),y=model(x).numpy())

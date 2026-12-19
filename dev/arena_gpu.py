"""离线批量推理使用本机已有 S42 权重，启动时与原 ONNX 对照。"""
from pathlib import Path
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.extend((str(ROOT/'dev/.export-libs'),str(Path(sys.base_prefix)/'Lib/site-packages')))
import torch
import torch.nn.functional as F
import onnx
from onnx import numpy_helper


class GPU:
    def __init__(self,size):
        torch.set_num_threads(1)
        torch.backends.cudnn.allow_tf32=False
        self.size=size
        self.x=torch.zeros(size,1012,34,device='cuda')
        model=onnx.load(str(ROOT/'assets/Mortal-S42-onnx/model.onnx'))
        self.w={t.name:torch.tensor(numpy_helper.to_array(t).copy(),device='cuda') for t in model.graph.initializer}
        self.folded=[tuple(self.w[k] for k in x.input[1:]) for x in model.graph.node
                     if x.op_type=='Conv' and x.input[1].startswith('onnx::Conv_')]
        assert len(self.folded)==40
        stream=torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):
            for _ in range(3):
                self.y=self.forward()
        torch.cuda.current_stream().wait_stream(stream)
        self.graph=torch.cuda.CUDAGraph()
        with torch.cuda.graph(self.graph):
            self.y=self.forward()
        self.checked=0

    def forward(self):
        def layer(p):
            return lambda k:self.w['brain.encoder.net.'+p+'.'+k]
        def bn(x,p):
            t=layer(p)
            return F.mish(F.batch_norm(x,t('running_mean'),t('running_var'),t('weight'),t('bias'),eps=.001))
        def dense(x,p):
            t=layer(p)
            return F.linear(x,t('weight'),t('bias'))
        x=F.conv1d(self.x,layer('0')('weight'),padding=1)
        for j,folded in enumerate(self.folded,1):
            prefix=str(j)+'.res_unit.'
            y=F.mish(F.conv1d(bn(x,prefix+'0'),*folded,padding=1))
            y=F.conv1d(y,layer(prefix+'5')('weight'),padding=1)
            p=str(j)+'.ca.shared_mlp.'
            def mlp(z):
                return dense(F.mish(dense(z,p+'0')),p+'2')
            x=x+y*torch.sigmoid(mlp(y.mean(2))+mlp(y.amax(2))).unsqueeze(2)
        x=F.mish(F.conv1d(bn(x,'41'),layer('43')('weight'),layer('43')('bias'),padding=1))
        x=F.mish(dense(x.flatten(1),'46'))
        return F.linear(x,self.w['dqn.net.weight'],self.w['dqn.net.bias'])

    def __call__(self,jobs):
        if len(jobs)>self.size:
            return np.concatenate([self(jobs[i:i+self.size]) for i in range(0,len(jobs),self.size)])
        x=np.stack([x for x,m in jobs])
        mask=np.stack([m for x,m in jobs])
        self.x[:len(jobs)].copy_(torch.from_numpy(x))
        self.graph.replay()
        out=self.y[:len(jobs)].cpu().numpy()
        adv=out[:,1:]
        q=adv+out[:,:1]-(adv*mask).sum(1,keepdims=True)/mask.sum(1,keepdims=True).clip(min=1)
        if self.checked<96:
            if not self.checked:
                from arena_local import CPU
                self.ref=CPU(4)
            ref=self.ref(jobs)
            assert np.allclose(q[mask],ref[mask],atol=.001,rtol=.0001),np.max(abs(q[mask]-ref[mask]))
            assert (np.where(mask,q,-np.inf).argmax(1)==np.where(mask,ref,-np.inf).argmax(1)).all()
            self.checked+=len(jobs)
            if self.checked>=96:
                print('CPU/GPU 一致',self.checked,flush=True)
        return q

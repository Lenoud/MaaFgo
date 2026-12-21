"""每回合从我方尼托状态页读取誓言，不能按随机机制猜测。"""
import mfaalog
from .ido_britomart import IdoNitocrisRuntime
from ..core.enums import Scene


class OathDefenseRuntime(IdoNitocrisRuntime):
    def _observe(self, **kwargs):
        state = super()._observe(**kwargs)
        if state.scene is not Scene.MAIN_BATTLE:
            return state
        if not any(servant.servant_id == '1101500' for servant in state.servants):
            raise RuntimeError('剧情尼托已退场，停止当前誓言方案')
        name='誓言-打开状态'
        result=self.ctx.run_task(name,pipeline_override={name:{
            'recognition':{'type':'TemplateMatch','param':{'template':'battle/scene_main_battle.png','roi':[1058,508,152,54],'green_mask':True}},
            'action':{'type':'LongPress','param':{'target':[170,445,2,2],'duration':1000}},'post_delay':500,'next':[],'on_error':[]}})
        if not(result and result.status.succeeded):
            raise RuntimeError('无法打开剧情尼托状态页')
        found=None
        for attempt in range(4):
            image=self.controller.post_screencap().wait().get()
            for kind, text in [('skill','不用技能之誓言'),('np','不用宝具之誓言'),('kill','不杀之誓言')]:
                node='誓言-读取-'+kind
                detail=self.ctx.run_recognition(node,image,pipeline_override={node:{'recognition':{'type':'OCR','param':{'roi':[260,150,770,500],'expected':[text],'threshold':0.8}}}})
                if detail and detail.hit:
                    found=kind
                    break
            if found:
                break
            if attempt<3:
                self.ctx.run_task('誓言-状态下翻',pipeline_override={'誓言-状态下翻':{'action':{'type':'Swipe','param':{'begin':[850,560,2,2],'end':[850,250,2,2],'duration':350}},'post_delay':400,'next':[]}})
        close=self.ctx.run_task('誓言-关闭状态',pipeline_override={'誓言-关闭状态':{
            'recognition':{'type':'OCR','param':{'roi':[450,95,340,95],'expected':['状态变化详细'],'threshold':0.8}},
            'action':{'type':'Click','param':{'target':[1085,60,2,2]}},'post_delay':300,'next':[],'timeout':3000,'on_error':[]}})
        if not found and self.decider.revived:
            found='free'
            mfaalog.info('[誓言防护] 显式复活恢复模式：状态页未发现誓言，按当前无誓言执行')
        if not found or not(close and close.status.succeeded):
            raise RuntimeError('誓言或状态关闭未确认，停止以避免违约')
        self.decider.oath=found
        mfaalog.info(f'[誓言防护] 当前誓言={found}；已关闭状态页，按限制决定技能与宝具')
        image=self.controller.post_screencap().wait().get()
        count=self.ctx.run_recognition('誓言-敌方人数',image,pipeline_override={'誓言-敌方人数':{'recognition':{'type':'OCR','param':{'roi':[770,45,240,45],'expected':['[1-6]名'],'threshold':0.8}}}})
        if count and count.hit:
            import re
            text=getattr(count.best_result,'text','')
            values=re.findall('[1-6]',text)
            if values:self.decider.enemy_count=int(values[-1])
        return state

PROFILE = {'title':'间岚会务·主题受众邀约编组','direction':'受众主题覆盖与嘉宾授权实时重排',
           'object':'专题圆桌的受众投票和嘉宾邀约许可','outcome':'含主题覆盖量、时段和授权修订的嘉宾邀约编组',
           'summary':'间岚的 5 人论坛筹备组汇总观众报名票与嘉宾可用日程，按目标覆盖挑圆桌邀约。撤回出场意向或独家排期后，相关人选会退出待邀组。',
           'workflow':['08:30 收齐春季专题报名分布。','09:00 按午场主题筛出可参加的嘉宾。','09:20 核对方法与政策主题覆盖。',
                       '10:00 收到主讲人的取消许可。','10:10 从可用名单更换首位邀约。','10:15 用当前编组指纹确认一组邀约。']}
POLICY = {'minimum_votes': 20, 'max_candidates': 18, 'organization_limit': 1, 'max_minutes': 180}
OTHER_POLICY = dict(POLICY, organization_limit=2)
RECORDS = [
    {'id':'PANEL-Q','kind':'panel','title':'春季专题午场','topic':'local','revision':2,'first':760,'last':900,
     'votes':{'methods':60,'policy':25,'examples':15}},
    {'id':'SP-01','kind':'speaker','title':'禾闻工程叙事','tags':['local'],'org':'Cedar','topics':{'methods':92,'examples':82},
     'consent':True,'revision':1,'windows':[[740,880]],'fee':1600},
    {'id':'SP-02','kind':'speaker','title':'春岸公共讨论','tags':['local'],'org':'Cliff','topics':{'policy':95},
     'consent':True,'revision':1,'windows':[[760,900]],'fee':900},
    {'id':'SP-03','kind':'speaker','title':'图江数据实践','tags':['local'],'org':'North','topics':{'methods':81,'examples':33},
     'consent':True,'revision':3,'windows':[[770,850]],'fee':1400},
    {'id':'SP-04','kind':'speaker','title':'禾闻现场案例','tags':['local'],'org':'Cedar','topics':{'examples':100},
     'consent':True,'revision':2,'windows':[[780,860]],'fee':1200},
    {'id':'SP-05','kind':'speaker','title':'远程临时观察员','tags':['local'],'org':'South','topics':{'methods':100},
     'consent':True,'revision':1,'windows':[[850,930]],'fee':900},
]
Q = {'text':'local','panel':'PANEL-Q','start':790,'end':840,'seats':2,'budget_cents':3000}
DEMOS = [(Q,'SP-01'),(dict(Q,budget_cents=1000),'SP-02'),(dict(Q,start=890,end=895),'SP-05'),(dict(Q,text='rural'),None)]
COMMANDS = {'withdraw_consent':'按演讲许可修订撤回，标出已锁定的邀约单。',
            'invite_panel':'确认当前议程下的一组邀约，跨场排期检查随即生效。'}
PUBLISHER_COMMANDS = {'withdraw_consent'}

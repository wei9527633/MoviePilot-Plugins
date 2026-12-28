let scope,views
export function init(shared){scope=shared}
export async function get(id){
 const name=id.replace(/^\.\//,'')
 if(!['Page','Config'].includes(name))throw Error('unknown component')
 if(!views){const factory=await Object.values(scope.vue)[0].get();views=create(await factory())}
 return ()=>views[name]
}
function create(Vue){
 const {ref,reactive,computed,onMounted,onUnmounted,h,watch}=Vue
 const Style=()=>h('style',null,/*style*/)
 const props=['api','pluginId','initialConfig','show_switch'],emits=['layout','switch','close','save']
 const root='plugin/EmbySubRefiner/'
 const unwrap=x=>x?.success===true && 'data' in x?x.data:x
 const time=t=>t?new Date(t*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'—'
 function duration(s){return s>0?Math.floor(s/60)+'分'+Math.floor(s%60)+'秒':'—'}
 const Cover={props:['api','uid','title'],setup(p){
   let version=0, observer
   const src=ref(''),box=ref(null)
   function clear(){++version;if(src.value)URL.revokeObjectURL(src.value);src.value=''}
   async function load(){
     const v=++version
     try{
       const b=await p.api.get(root+'picture',{params:{uid:p.uid},responseType:'blob',feedback:'silent'})
       if(v===version&&b?.size&&b.type==='image/jpeg')src.value=URL.createObjectURL(b)
     }catch{}
   }
   onMounted(()=>{
     if(!window.IntersectionObserver)return load()
     observer=new IntersectionObserver(items=>{if(items[0]?.isIntersecting){observer.disconnect();load()}})
     observer.observe(box.value)
   })
   watch(()=>p.uid,()=>{clear();load()})
   onUnmounted(()=>{clear();observer?.disconnect()})
   return ()=>h('div',{class:'sf-cover',ref:box},src.value?h('img',{src:src.value,alt:p.title}):h('span',null,p.title?.slice(0,14)))
 }}
 const Page={props,emits,components:{Style,Cover},render:/*Page*/,setup(p,{emit}){
  emit('layout',{maxWidth:'72rem'})
  const data=ref({jobs:[],favorites:[]}),error=ref(''),notice=ref(''),tab=ref('history'),query=ref(''),page=ref(1),busy=ref(false)
  const filter=ref('all'),text=ref(''),sheet=ref(null),section=ref(1),changes=ref({}),now=ref(Date.now()/1000)
  const steps=['queued','extract','send','infer','deliver','notify','verify']
  const queue=computed(()=>data.value.jobs.filter(x=>steps.includes(x.step)).reverse())
  const active=computed(()=>queue.value.find(x=>x.step!=='queued'&&!x.hold)||queue.value[0])
  const history=computed(()=>data.value.jobs.filter(x=>!steps.includes(x.step)).sort((a,b)=>b.finished-a.finished))
  const tabs=computed(()=>[['history','制作历史',history.value.length],['queue','任务队列',queue.value.length],['favorites','当前收藏',data.value.favorites.length]])
  const list=computed(()=>(tab.value==='queue'?queue.value:tab.value==='favorites'?data.value.favorites:history.value).filter(x=>x.title.toLowerCase().includes(query.value.trim().toLowerCase())))
  const results=computed(()=>(sheet.value?.rows||[]).filter(x=>(filter.value==='all'||(filter.value==='risk'?x.flags.length:x.changed))&&[x.text,x.zh,x.old].some(s=>s.includes(text.value.trim()))))
  const dirty=computed(()=>Object.keys(changes.value).length)
  watch([tab,query],()=>page.value=1)
  watch([text,filter],()=>section.value=1)
  let timer,clock,refreshing=false,initial=true
  async function refresh(){
   if(refreshing)return
   refreshing=true
   try{
    const d=unwrap(await p.api.get(root+'overview',{feedback:'silent'}))
    if(!d?.jobs)throw Error()
    data.value=d
    if(initial){tab.value=queue.value.length?'queue':'history';initial=false}
    if((page.value-1)*8>=list.value.length)page.value=1
    error.value=''
   }catch{error.value='读取状态失败，请检查 MoviePilot 连接。'}
   finally{refreshing=false}
  }
  onMounted(()=>{refresh();timer=setInterval(refresh,8000);clock=setInterval(()=>now.value=Date.now()/1000,1000)})
  onUnmounted(()=>{clearInterval(timer);clearInterval(clock)})
  async function act(action,uid){
   if(busy.value)return
   if(action==='cancel'&&!confirm('取消本次制作？已交付的字幕不会被更改。'))return
   if(action==='enqueue'&&!confirm('按当前设置制作该收藏，完成后执行已启用的回传和整理。继续吗？'))return
   busy.value=true;notice.value=''
   try{
    const r=unwrap(await p.api.post(root+(action==='scan'?'scan':'action'),null,{params:{action,uid},feedback:'silent'}))
    notice.value=r.error||r.message
    if(action==='enqueue'&&!r.error)tab.value='queue'
    await refresh()
   }catch{notice.value='操作未确认，请刷新后核对。'}
   finally{busy.value=false}
  }
  async function open(uid){
   busy.value=true
   try{
    const r=unwrap(await p.api.get(root+'review',{params:{uid},feedback:'silent'}))
    if(!r.rows){notice.value=r.error||'暂无字幕';return}
    sheet.value={...r,uid};filter.value='all';text.value='';changes.value={};section.value=1;notice.value=''
   }catch{notice.value='字幕读取失败。'}finally{busy.value=false}
  }
  function close(){if(!dirty.value||confirm('放弃尚未保存的修改？'))emit('close')}
  function back(){if(!dirty.value||confirm('放弃尚未保存的修改？')){sheet.value=null;notice.value='';changes.value={}}}
  async function save(){
   const s=sheet.value
   busy.value=true
   try{
    const r=unwrap(await p.api.post(root+'edit',{id:s.uid,revision:s.revision,changes:changes.value},{feedback:'silent'}))
    if(r.message)await open(s.uid)
    notice.value=r.error||r.message
   }catch{notice.value='未能保存，请重试。'}finally{busy.value=false}
  }
  function download(key){
    const s=sheet.value
    const data=s.rows.map(r=>[r.i,r.span,key==='ja'?r.text:changes.value[r.i]??r.zh].join('\n')).join('\n\n')+'\n'
    const a=document.createElement('a')
    a.download=s.title+'.'+(key==='ja'?(s.language||'ja'):key)+'.srt'
    a.href=URL.createObjectURL(new Blob([data],{type:'text/plain;charset=utf-8'}))
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
  }
  return {data,refresh,act,time,duration,error,notice,busy,tab,tabs,query,list,active,steps,queue,history,page,sheet,filter,text,section,results,changes,dirty,open,save,download,back,close,now}
 }}
 const Config={props,emits,components:{Style},render:/*Config*/,setup(p,{emit}){
  emit('layout',{maxWidth:'57rem'})
  const model=reactive({...p.initialConfig}),servers=ref([]),users=ref([]),error=ref(''),loading=ref(false),tab=ref(0)
  const env=ref({runtime:'working'}),ticket=ref(''),hook=ref(''),connecting=ref(false)
  const runtimeLabel=computed(()=>({
   working:'正在检查或安装网盘组件…',ready:'网盘组件已就绪',missing:'首次使用请准备网盘组件',
   failed:'安装失败，请检查软件源、磁盘和 Python 版本',no_uv:'缺少 uv，请更新官方 MoviePilot 容器'
  })[env.value.runtime]||'未能检测环境')
  let timer,closed=false
  onUnmounted(()=>{closed=true;clearTimeout(timer)})
  async function configure(action){
   if(connecting.value)return
   const value=action==='pair'?ticket.value:action==='hook'?hook.value:''
   if(value&&(action==='pair'?model.worker_url:env.value.hook)&&!confirm('立即更新已保存的连接？'))return
   connecting.value=true
   clearTimeout(timer)
   error.value=''
   try{
    const r=unwrap(await p.api.post(root+'setup',{action,value},{feedback:'silent'}))
    if(!r||r.success===false)throw Error()
    if(r.error){error.value=r.error;return}
    if(action==='pair'&&r.paired){model.worker_url=r.paired;ticket.value=''}
    if(action==='hook'&&r.hook)hook.value=''
    env.value={...env.value,...r}
    if(!model.worker_url&&r.paired)model.worker_url=r.paired
    if(r.message)error.value=r.message
    if(r.runtime==='ready')await load(false)
   }catch{error.value='请使用管理员账号检查插件连接。';if(!value)env.value.runtime='unknown'}
   finally{
    connecting.value=false
    if(!closed&&env.value.runtime==='working')timer=setTimeout(()=>configure('check'),2500)
   }
  }
  async function load(reset){
   loading.value=true;error.value=''
   if(reset)model.users=[]
   try{
    const r=unwrap(await p.api.get(root+'accounts',{params:{server:model.server||''},feedback:'silent'}))
    if(!Array.isArray(r.users))throw Error()
    servers.value=r.servers;users.value=r.users;model.server=r.server
   }catch{error.value='无法读取 Emby 账号，请检查媒体服务器。'}
   finally{loading.value=false}
  }
  onMounted(async()=>{
   try{
    const r=unwrap(await p.api.get('plugin/form/'+p.pluginId))
    Object.assign(model,{...r.model,...p.initialConfig})
    if(!Array.isArray(model.users))model.users=[]
    await configure('check')
   }catch{error.value='未读到设置，请重试。'}
  })
  function save(){
    if(ticket.value||hook.value){error.value='请先配对 Mac 或保存地址，也可清空未提交的输入框。';return}
    if(model.enabled&&env.value.runtime!=='ready'){error.value='请先准备网盘组件。';return}
    if(model.upload&&!env.value.hook){error.value='请在片库交付中保存 OneStrm 快速扫描地址。';return}
    if(model.enabled&&(!model.worker_url||!model.users?.length||model.users.some(id=>!users.value.some(u=>u.id===id)))){error.value='请填写引擎地址并选择可用的 Emby 账号。';return}
    if(model.cleanupOld&&model.upload&&model.moveTo&&!confirm('确认在新字幕校验后清除本次旧字幕，并在全部文件核验后清理群晖旧目录？'))return
    emit('save',JSON.parse(JSON.stringify(model)))
  }
  return {model,servers,users,error,loading,load,tab,save,env,runtimeLabel,ticket,hook,connecting,configure}
 }}
 return {Page,Config}
}

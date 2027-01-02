let shared, components
export function init(scope) { shared = scope }
export async function get(name) {
  const key = name.replace(/^\.\//,'')
  if (!['Page','Config'].includes(key)) throw Error('Unknown component')
  if (!components) {
    const provider = Object.values(shared.vue)[0]
    const factory = await provider.get()
    components = create(await factory())
  }
  return () => components[key]
}

function create(Vue) {
  const {ref, computed, reactive, onMounted, onUnmounted, watch, h, resolveComponent} = Vue
  const Style = () => h('style', null, /*CSS*/)
  // Inline strokes also work when MoviePilot has no MDI webfont installed.
  const paths = {
    edit:'M14 5l5 5M4 20l5-1 12-12-5-5L4 14z',
    clock:'M12 7v6l3 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
    search:'M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0',
    close:'M5 5l14 14M19 5L5 19',
    refresh:'M20 5v6h-6M20 11a8 8 0 1 0-2 7',
    film:'M3 4h18v16H3zM7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4M10 12l2 2 3-4',
    pending:'M8 5H5v16h14V5h-3M9 3h6v4H9zM12 11v3M12 17v.1',
    folder:'M21 10V7H11L9 4H3v15h7M19 15a4 4 0 1 1-8 0 4 4 0 1 1 8 0M18 18l4 4',
    pulse:'M2 12h5l3-9 4 18 3-9h5',
    tune:'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4v4M17 10v4M6 16v4',
    ingest:'M3 5h6l2 2h10v13H3zM8 14h8m-3-3 3 3-3 3',
    translate:'M3 6h12M9 3v3M5 9l7 8M13 6Q11 15 3 18M13 21l4-10 4 10M15 18h4',
    artwork:'M3 4h18v16H3zM3 17l6-6 4 4 3-3 5 5M16 8h.1',
    calendar:'M3 5h18v16H3zM7 3v4M17 3v4M3 10h18M8 15l3 3 5-5',
    tools:'M14 4a5 5 0 0 0-5 7l-6 6 4 4 6-6a6 6 0 0 0 7-7l-4 4-4-4 4-4z',
    grid:'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
    list:'M3 6h1m4 0h13M3 12h1m4 0h13M3 18h1m4 0h13'
  }
  const Glyph = ({name})=>h('svg',{class:'jo-icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':name==='close'?2.2:1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'},[h('path',{d:paths[name]})])
  const props = ['api','pluginId','initialConfig','show_switch']
  const emits = ['layout','close','save','switch']
  const unwrap = x => x && typeof x.success === 'boolean' && 'data' in x && x.success ? x.data : x
  const root = 'plugin/JavOrganizer/'
  const short = s => (s||'').split('/').pop()
  function when(t) {
    if (t === -1) return '需人工处理'
    if (t === 0) return '下轮监控处理'
    if (!t || t*1000 <= Date.now()) return '已到重试时间'
    return new Date(t*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
  }
  function testTools(api) {
    const checking = ref(false), results = ref([])
    let stopped = false
    onUnmounted(()=>stopped=true)
    async function test(list) {
      if(checking.value) return
      checking.value=true
      results.value=[]
      try {
        for(const service of list) {
          if(stopped) break
          try {
            const res = unwrap(await api.post(root+'check',null,{params:{service},timeout:60000,feedback:'silent'}))
            results.value.push(res.result || '检测未返回结果')
          } catch { results.value.push(service+' 请求未完成') }
        }
      } finally { checking.value=false }
    }
    return {test,checking,results}
  }
  // Authenticated images never include a token in the URL.
  const Picture = {
    props:['api','url','alt'],
    setup(p) {
      const src=ref('')
      let seq=0,observer
      const holder=ref(null), visible=ref(false)
      onMounted(()=>{
        if(!window.IntersectionObserver){visible.value=true;return}
        observer=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting)){visible.value=true;observer.disconnect()}},{rootMargin:'120px'})
        observer.observe(holder.value)
      })
      function clear(){seq++;if(src.value)URL.revokeObjectURL(src.value);src.value=''}
      watch([()=>p.url,visible],async ([url,show])=>{
        if(!show)return
        clear()
        const ticket=seq
        try {
          const blob=await p.api.get(url,{responseType:'blob',feedback:'silent'})
          if(ticket===seq && blob?.size && blob.type.startsWith('image/')) src.value=URL.createObjectURL(blob)
        } catch {}
      },{immediate:true})
      onUnmounted(()=>{observer?.disconnect();clear()})
      return ()=>h('span',{class:'jo-picture',ref:holder},[src.value ? h('img',{src:src.value,alt:p.alt,loading:'lazy'}) : h('span',{class:'jo-fallback'},p.alt)])
    }
  }

  const Page = {
    props,emits,components:{Style,Picture,Glyph},render:/*Page*/,
    setup(p,{emit}) {
      emit('layout',{maxWidth:'72rem'})
      const api=p.api, data=ref(null), page=ref(1), total=ref(0), rows=ref([])
      const section=ref('issues'), state=ref(''), query=ref(''), posters=ref(false)
      const chosen=ref([]), modal=ref(null), number=ref(''), loading=ref(false), error=ref(''), submitting=ref(false)
      const previewing=ref(false), plan=ref(null)
      const reasons={not_free:'非免费',no_number:'无番号',seeders:'做种不足',size:'超体积',no_sub:'无中字',dup:'重复或下载中',space:'预留空间不足',review:'版本需复核',handled:'已有升级记录'}
      const phases={submitted:'已提交，等待下载或整理',duplicate:'已跳过重复种子',switching:'复核原播放路径',staging:'准备新版',verify:'等待核验',archiving:'处理旧版',done:'已完成',review:'需复核'}
      async function previewLtx(){
        if(previewing.value)return
        previewing.value=true
        try{plan.value=unwrap(await api.get(root+'mteam_preview',{feedback:'silent'}))}
        catch{plan.value={error:'预览失败，请检查站点和下载器'}}
        finally{previewing.value=false}
      }
      const notice=ref(''),updated=ref('—')
      const tabs=[['issues','待处理'],['history','入库记录'],['services','服务状态'],['report','维护结果'],['replacements','替换记录'],['ltx','馒头预览']]
      const filters=computed(()=>section.value==='issues'?
        [['','全部状态'],['number','需改番号'],['no_meta','未找到资料'],['network','来源异常'],['manual','手动重试'],['scheduled','已安排']]:
        [['','全部记录'],['today','今日成功'],['成功','整理成功'],['missing','附件缺失'],['complete','附件齐全'],['失败','失败'],['跳过','跳过']])
      const actions={dismiss:'删除待处理记录',cancelOffline:'取消 115 批量离线任务',retry:'手动重试',correct:'修正并重试',review:'标记已复核',repair:'补缺失附件',subtitle:'只补字幕',audit:'检查附件',translate:'重新翻译',poster:'更换封面',rescrape:'重新刮削'}
      const hints={
        qb_timeout:'尚未确认整理结果，可能仍在排队或上传。成功入库后自动移除。',qb_review:'请核对文件清单、番号和分盘。',qb_failed:'整理未完成，请检查来源和目标。',
        number:'未识别出有效番号，请核对文件名并填写正确番号。',
        network:'连接或刮削源异常。首次失败后最多自动重试两次，分别等待 5 和 10 分钟。手动重试只执行一次。',
        no_meta:'未匹配到资料，已停止自动重试。可修改番号或在资料上线后手动重试。',
        verify:'转存结果尚未核实，请核对两端文件和大小后再确认。',
        conflict:'目标已有文件，请核对版本和文件大小，避免覆盖。',
        subtitle:'请核对字幕是否已正确匹配和转存。'
      }
      const details={
        dismiss:'删除所选记录并取消尚未执行的 115 重试。默认保留所有文件，已在执行的任务不会中断。',
        retry:'用原文件重试。已上传的视频优先补齐缺失项，成功后按设置延迟清理 qB。115 转存由监控接手，字幕只补缺失项。已成功或执行中的任务不会重复提交。',correct:'修改本条识别结果，不更改源文件名。下一轮 115 监控时处理。',
        review:'请先核对来源和目标。确认后从待处理列表移除，保留文件，不再自动处理这条记录。',
        audit:'只读取视频、封面、NFO 和外置字幕的状态，不修改文件。',
        repair:'仅补缺失的 NFO、封面和外置字幕，保留现有文件。',subtitle:'已有匹配的外挂字幕时自动跳过，不修改其他附件。',
        translate:'使用已保存的翻译设置重新生成 NFO。原 NFO 保留为 .bak。',
        rescrape:'重新获取在线资料并更新 NFO。原 NFO 保留为 .bak，不移动视频。',
        poster:'重新获取在线封面并按当前角标设置生成海报。原海报保留为 .bak。'
      }
      const services=computed(()=>{
        const d=data.value
        if(!d) return []
        const now=Date.now()/1000
        const list=d.sites.map(site=>{
          const s=d.sources[site]||{}
          return {name:site,state:s.until_ts>now?'冷却中':s.calls?'已启用':'暂无记录',
            text:s.calls?'命中 '+s.hits+' / '+s.calls+' · 异常 '+s.errors+' · 平均 '+(s.elapsed/s.calls).toFixed(2)+' 秒':'尚无请求统计',
            until:s.until_ts,probe:site}
        })
        return [{name:'馒头搜索',state:d.cooldown.until>now?'冷却中':d.mteam?'已启用':'未启用',text:d.cooldown.page?'限流于第 '+d.cooldown.page+' 页':'按计划搜索',until:d.cooldown.until},
          {name:'AI 翻译',state:d.ai_until>now?'冷却中':d.provider==='off'?'未启用':'已配置',text:(d.mac_managed?'Sakura · Mac 按需启动':d.provider)+' · 词典'+(d.dict_ready?'就绪':'未就绪'),until:d.ai_until,probe:'ai'},
          {name:'115 转存',state:d.monitor?'已启用':'未启用',text:'待补传 '+d.pending+' 个目录',probe:'115'},
          {name:'qB 清理',state:d.cleanup?'已启用':'未启用',text:'待复核 '+d.review+' 条',probe:'qb'},...list]
      })
      const filteredServices=computed(()=>services.value.filter(s=>
        s.name.toLowerCase().includes(query.value.trim().toLowerCase()) &&
        (!state.value||(state.value==='cooling'?s.state==='冷却中':s.state!=='未启用'))))
      const cards=computed(()=>{
        const d=data.value
        return d?[
          ['今日入库',d.stats.today_ok,'累计 '+d.stats.total_ok.toLocaleString('zh-CN')+' 部','history','today','ok','film'],
          ['待处理',d.issue_total,'失败记录与手动重试','issues','','warn','pending'],
          ['附件缺失',d.checked?d.missing:'—',d.checked?'已检查 '+d.checked+' 条':'尚未检查','history','missing','blue','folder'],
          ['服务冷却',services.value.filter(s=>s.state==='冷却中').length,'共 '+services.value.length+' 项服务','services','cooling','blue','pulse']
        ]:[]
      })
      const tasks=computed(()=>data.value?.report||{})
      const bo=computed(()=>data.value?.offline||{})
      const canRetry=r=>['network','no_meta','conflict','verify','subtitle','qb_timeout','qb_failed','qb_review'].includes(r.reason)&&r.retry_at!==0&&!r.inflight
      const canCorrect=r=>['network','no_meta','number'].includes(r.reason)&&r.retry_at!==0&&!r.inflight
      const eligible=computed(()=>rows.value.filter(r=>section.value==='issues'||r.status==='成功'))
      const checked=computed(()=>eligible.value.filter(r=>chosen.value.includes(r.id)))
      const retryable=computed(()=>checked.value.filter(canRetry))
      const localIssue=r=>r.reason?.startsWith('qb_')
      const canDeleteFile=r=>!r.inflight&&r.retry_at!==0&&['number','no_meta','network','conflict','qb_failed'].includes(r.reason)
      const busy=computed(()=>data.value?.busy||submitting.value)
      const missing=r=>['nfo','poster','subtitle'].filter(k=>r[k]===false).map(k=>({nfo:'NFO',poster:'封面',subtitle:'字幕'})[k]).join('、')
      const reportLine=r=>r.error || (r.written?.length?'已写入 '+r.written.join('、'):r.video===false?'视频缺失':missing(r)?'缺少 '+missing(r):r.video?'附件齐全':'')
      let seq=0, timer, debounce, closed=false
      async function loadRows() {
        const token=++seq
        chosen.value=[]
        loading.value=false
        if(!['issues','history'].includes(section.value))return
        loading.value=true
        try {
          const res=unwrap(await api.get(root+'feed',{params:{section:section.value,query:query.value,state:state.value,page:page.value,limit:12}}))
          if(token!==seq)return
          rows.value=res.items;total.value=res.total;page.value=res.page
        } catch {if(token===seq){rows.value=[];total.value=0;error.value='记录加载失败，请刷新'}}
        finally{if(token===seq)loading.value=false}
      }
      function go(tab,filter=''){
        clearTimeout(debounce)
        section.value=tab;state.value=filter;page.value=1;query.value='';rows.value=[];total.value=0;loadRows()
      }
      function search(ms=0){clearTimeout(debounce);++seq;chosen.value=[];loading.value=true;page.value=1;debounce=setTimeout(loadRows,ms)}
      function next(n){page.value+=n;loadRows()}
      let request=0
      async function refresh(full=true) {
        const token=++request
        clearTimeout(timer)
        try {
          const info=unwrap(await api.get(root+'overview'))
          if(closed||token!==request)return
          const finished=data.value?.busy&&!info.busy
          if(data.value?.offline?.cancelling && !info.offline.cancelling)
            notice.value=info.offline.queue_id===data.value.offline.queue_id?'任务已停止，归档失败，请重新取消':'已取消离线任务，队列和断点已备份'
          data.value=info;error.value='';updated.value=new Date().toLocaleTimeString('zh-CN',{hour12:false})
          if(full||finished||(section.value==='issues'&&rows.value.some(r=>r.inflight)&&!chosen.value.length&&!modal.value))await loadRows()
          if(!closed&&token===request&&(info.busy||(info.subtitle_prefetch && info.subtitle_prefetch.state!=='idle')||rows.value.some(r=>r.inflight)||info.manual?.running||info.offline.cancelling||info.offline.running||info.retranslate?.running))
            timer=setTimeout(()=>refresh(false),(info.busy||info.offline.cancelling)?1500:8000)
        } catch {error.value='读取插件状态失败，请刷新重试'}
      }
      let priorFocus
      watch(modal,dialog=>Vue.nextTick(()=>{
        if(dialog)document.querySelector('.jo .jo-modal input,.jo .jo-modal button')?.focus()
        else if(priorFocus?.isConnected)priorFocus.focus()
      }))
      function open(action,items=[],before=0){
        if(!modal.value)priorFocus=document.activeElement
        number.value=items[0]?.corrected||''
        modal.value={action,items,before,files:false,row:items[0],offline:bo.value}
      }
      async function cancelOffline(){
        if(submitting.value)return
        const dialog=modal.value
        submitting.value=true
        try {
          const res=unwrap(await api.post(root+'cancel_offline',null,{params:{queue_id:dialog.offline.queue_id}}))
          if(!res?.success){dialog.error=res?.message||'取消失败，请刷新后再试';return}
          modal.value=null
          notice.value=res.pending?'正在停止当前批次…':'已取消离线任务，队列和断点已备份'
          await refresh(false)
          if(res.pending && !error.value && !bo.value.cancelling)
            notice.value=bo.value.queue_id===dialog.offline.queue_id?'归档失败，请重新取消':'已取消离线任务，队列和断点已备份'
        } catch {dialog.error='请求未确认，请关闭提示并刷新查看任务状态'}
        finally{submitting.value=false}
      }
      async function dismiss(dialog){
        const items=dialog.items
        const files=dialog.files
        const groups=files?items.map(r=>[r]):[items]
        const failed=[]
        let removed=0
        submitting.value=true
        try{
          for(const group of groups){
            const params={action:files?'delete_source':'dismiss',ids:group.map(r=>r.id).join(','),stamps:group.map(r=>r.stamp).join(',')}
            try{
              const res=unwrap(await api.post(root+'maintenance',null,{params}))
              if(res?.success&&res.removed===group.length)removed+=res.removed
              else failed.push({row:group[0],reason:res?.message||'记录已变化，请刷新核对'})
            }catch{
              failed.push({row:group[0],reason:'未确认操作结果，已停止后续删除，请刷新核对'})
              break
            }
          }
          notice.value='已删除 '+removed+' 条记录'+(files?'及对应源文件':'，保留源文件')
          if(failed.length)modal.value={action:'dismiss',results:failed,items:[],summary:notice.value}
          else modal.value=null
          await refresh()
        }finally{submitting.value=false}
      }
      async function retry(items){
        submitting.value=true
        const results=[]
        try{
          for (const row of items){
            try{
              const params={action:'manual_retry',ids:String(row.id),stamps:row.stamp}
              const res=unwrap(await api.post(root+'maintenance',null,{params}))
              results.push({row,ok:!!res?.success,reason:res?.message||'未收到处理结果'})
            }catch{
              results.push({row,ok:false,reason:'请求未确认，已停止提交后续项目。请刷新后查看。'})
              break
            }
          }
          const summary='手动重试 · 已处理 '+results.filter(x=>x.ok).length+' / '+items.length+' 条'
          notice.value=summary
          modal.value={action:'retry',items:[],results,summary}
          await refresh()
        }finally{submitting.value=false}
      }
      async function submit(){
        if(busy.value||!data.value.enabled)return
        if(modal.value.action==='retry')return retry(modal.value.items)
        if(modal.value.action==='dismiss')return dismiss(modal.value)
        const {action,items,before}=modal.value
        const params={action:action==='correct'?'retry':action,ids:items.map(r=>r.id).join(','),before,limit:12}
        if(action==='correct'){
          params.number=number.value.trim().toUpperCase()
          if(!params.number){modal.value.error='请填写番号';return}
        }
        submitting.value=true
        try {
          const res=unwrap(await api.post(root+'maintenance',null,{params}))
          if(!res?.success){modal.value.error=res?.message||'任务未提交';return}
          modal.value=null
          if(!['correct','retry','review'].includes(action))go('report')
          await refresh()
        } catch {if(modal.value)modal.value.error='请求未确认，请刷新后检查执行状态'}
        finally{submitting.value=false}
      }
      function all(){chosen.value=checked.value.length===eligible.value.length?[]:eligible.value.map(r=>r.id)}
      onMounted(async()=>{await refresh();if(data.value&&!data.value.issue_total)go('history')})
      onUnmounted(()=>{closed=true;clearTimeout(timer);clearTimeout(debounce)})
      return {plan,previewing,reasons,phases,previewLtx,data,section,query,state,posters,chosen,loading,busy,modal,number,error,submitting,tabs,filters,actions,details,
        cards,hints,filteredServices,bo,rows,checked,eligible,canRetry,canCorrect,retryable,localIssue,canDeleteFile,reportLine,missing,tasks,when,short,page,total,
        refresh,go,search,next,open,submit,all,root,notice,updated,cancelOffline,...testTools(api)}
    }
  }
  /*CONFIG_SETUP*/
  return {Page,Config}
}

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
      let seq=0
      function clear(){seq++;if(src.value)URL.revokeObjectURL(src.value);src.value=''}
      watch(()=>p.url,async url=>{
        clear()
        const ticket=seq
        try {
          const blob=await p.api.get(url,{responseType:'blob',feedback:'silent'})
          if(ticket===seq && blob?.size && blob.type.startsWith('image/')) src.value=URL.createObjectURL(blob)
        } catch {}
      },{immediate:true})
      onUnmounted(clear)
      return ()=>src.value ? h('img',{src:src.value,alt:p.alt,loading:'lazy'}) : h('span',{class:'jo-fallback'},p.alt)
    }
  }

  const Page = {
    props,emits,components:{Style,Picture},render:/*Page*/,
    setup(p,{emit}) {
      emit('layout',{maxWidth:'76rem'})
      const api=p.api, data=ref(null), page=ref(1), total=ref(0), rows=ref([])
      const section=ref('issues'), state=ref(''), query=ref(''), posters=ref(false)
      const chosen=ref([]), modal=ref(null), number=ref(''), loading=ref(false), error=ref(''), submitting=ref(false)
      const tabs=[['issues','待处理'],['history','入库记录'],['services','服务状态'],['report','维护结果']]
      const filters=computed(()=>section.value==='issues'?
        [['','全部状态'],['number','需改番号'],['no_meta','未找到资料'],['network','来源异常'],['review','需复核'],['scheduled','已安排']]:
        [['','全部记录'],['today','今日成功'],['成功','整理成功'],['missing','附件缺失'],['complete','附件齐全'],['失败','失败'],['跳过','跳过']])
      const actions={retry:'安排重试',correct:'修正并重试',review:'标记已复核',repair:'补缺失附件',subtitle:'只补字幕',audit:'检查附件',translate:'重新翻译',poster:'更换封面',rescrape:'重新刮削'}
      const hints={
        number:'未识别出有效番号，请核对文件名并填写正确番号。',
        network:'连接或刮削源异常，系统将按退避时间重试。',
        no_meta:'尚未匹配到资料。可以核对番号，或等待下轮重试。',
        verify:'转存结果尚未核实，请核对两端文件和大小后再确认。',
        conflict:'目标已有文件，请核对版本和文件大小，避免覆盖。',
        subtitle:'请核对字幕是否已正确匹配和转存。'
      }
      const details={
        retry:'只重试所选任务，下一轮 115 监控时处理。',correct:'修改本条识别结果，不更改源文件名。下一轮 115 监控时处理。',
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
          {name:'AI 翻译',state:d.ai_until>now?'冷却中':d.provider==='off'?'未启用':'已配置',text:d.provider+' · 词典'+(d.dict_ready?'就绪':'未就绪'),until:d.ai_until,probe:'ai'},
          {name:'115 转存',state:d.monitor?'已启用':'未启用',text:'待补传 '+d.pending+' 个目录',probe:'115'},
          {name:'qB 清理',state:d.cleanup?'已启用':'未启用',text:'待复核 '+d.review+' 条',probe:'qb'},...list]
      })
      const filteredServices=computed(()=>services.value.filter(s=>
        s.name.toLowerCase().includes(query.value.trim().toLowerCase()) &&
        (!state.value||(state.value==='cooling'?s.state==='冷却中':s.state!=='未启用'))))
      const cards=computed(()=>{
        const d=data.value
        return d?[
          ['今日入库',d.stats.today_ok,'累计成功 '+d.stats.total_ok+' 条','history','today','ok','mdi-movie-open-check-outline'],
          ['待处理',d.issue_total,'115 失败与人工复核','issues','','warn','mdi-clipboard-alert-outline'],
          ['附件缺失',d.checked?d.missing:'—',d.checked?'已检查 '+d.checked+' 条':'尚未检查','history','missing','blue','mdi-folder-search-outline'],
          ['服务冷却',services.value.filter(s=>s.state==='冷却中').length,'查看来源与连接状态','services','','blue','mdi-pulse']
        ]:[]
      })
      const tasks=computed(()=>data.value?.report||{})
      const bo=computed(()=>data.value?.offline||{})
      const canRetry=r=>['network','no_meta'].includes(r.reason)&&r.retry_at!==0
      const eligible=computed(()=>rows.value.filter(r=>section.value==='issues'?canRetry(r):r.status==='成功'))
      const checked=computed(()=>eligible.value.filter(r=>chosen.value.includes(r.id)))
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
      function search(ms=0){clearTimeout(debounce);page.value=1;debounce=setTimeout(loadRows,ms)}
      function next(n){page.value+=n;loadRows()}
      let request=0
      async function refresh(full=true) {
        const token=++request
        clearTimeout(timer)
        try {
          const info=unwrap(await api.get(root+'overview'))
          if(closed||token!==request)return
          const finished=data.value?.busy&&!info.busy
          data.value=info;error.value=''
          if(full||finished)await loadRows()
          if(!closed&&token===request&&(info.busy||info.manual?.running||info.offline.running||info.retranslate?.running))
            timer=setTimeout(()=>refresh(false),info.busy?1500:8000)
        } catch {error.value='读取插件状态失败，请刷新重试'}
      }
      function open(action,items=[],before=0){
        number.value=items[0]?.corrected||''
        modal.value={action,items,before,row:items[0]}
      }
      async function submit(){
        if(busy.value||!data.value.enabled)return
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
      return {data,section,query,state,posters,chosen,loading,busy,modal,number,error,submitting,tabs,filters,actions,details,
        cards,hints,filteredServices,bo,rows,checked,eligible,canRetry,reportLine,missing,tasks,when,short,page,total,
        refresh,go,search,next,open,submit,all,root,...testTools(api)}
    }
  }
  /*CONFIG_SETUP*/
  return {Page,Config}
}

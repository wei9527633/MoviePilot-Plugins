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
    close:'M5 5l14 14M19 5L5 19',
    refresh:'M20 5v6h-6M20 11a8 8 0 1 0-2 7',
    tune:'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4v4M17 10v4M6 16v4',
    calendar:'M3 5h18v16H3zM7 3v4M17 3v4M3 10h18M8 15l3 3 5-5',
  }
  const Glyph = ({name})=>h('svg',{class:'csl-icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':name==='close'?2.2:1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'},[h('path',{d:paths[name]})])
  const props = ['api','pluginId','initialConfig','show_switch']
  const emits = ['layout','close','save','switch']
  const unwrap = x => x && typeof x.success === 'boolean' && 'data' in x && x.success ? x.data : x
  const root = 'plugin/CustomSiteLogin/'
  const sections=['基础与计划','98 堂','Chiphell','颠影','通知与每日查漏','凭据与存储']
  const siteIndex={sehuatang:1,chiphell:2,dian115:3}
  let nextSection=0
  const Snapshot={
    props:['api'],render:/*Snapshot*/,
    setup(p){
      const info=ref(), error=ref(false), busy=ref(false)
      async function check(){
        busy.value=true;error.value=false
        try{
          const result=unwrap(await p.api.get(root+'credentials',{timeout:20000}))
          if(!result?.sources)throw Error()
          info.value=result
        }catch{error.value=true}
        finally{busy.value=false}
      }
      onMounted(check)
      return {info,error,busy,check}
    }
  }
  const Page={
    props,emits,components:{Style,Glyph,Snapshot},render:/*Page*/,
    setup(p,{emit}){
      emit('layout',{maxWidth:'70rem'})
      const data=ref(), error=ref(''), busy=ref(false), posting=ref(false)
      const status=ref(''), site=ref(''), key=ref(''), modal=ref(''), dialog=ref()
      const date=ref(''), range=ref(30), view=ref('logs'), filter=ref('all'), page=ref(1)
      const all=computed(()=>data.value?.rows||[])
      const selected=computed(()=>all.value.find(x=>x.key===key.value))
      const siteRows=computed(()=>all.value.filter(x=>!site.value||x.site===site.value))
      const rows=computed(()=>siteRows.value.filter(x=>!status.value||x.group===status.value))
      const cards=computed(()=>{
        const count=k=>siteRows.value.filter(x=>x.group===k).length
        const n=siteRows.value.length
        return [['','今日进度',count('ok')+' / '+n],['ok','已完成',count('ok')],
                ['auto','自动处理中',count('auto')],['issue','需要处理',count('issue')]]
      })
      const records=computed(()=>{
        if(!selected.value)return []
        const today=Date.parse(data.value.now.slice(0,10))
        return selected.value[view.value].filter(r=>(date.value?r.day===date.value:
          !range.value||today-Date.parse(r.day)<range.value*86400000)
          &&(filter.value==='all'||r.ok===(filter.value==='ok')))
      })
      watch([view,date,range,filter],()=>page.value=1)
      const pages=computed(()=>Math.max(1,Math.ceil(records.value.length/10)))
      watch(pages,n=>page.value=Math.min(page.value,n))
      let timer, stopped=false
      async function refresh(){
        if(busy.value)return
        clearTimeout(timer)
        busy.value=true;error.value=''
        try{
          const result=unwrap(await p.api.get(root+'dashboard'))
          if(!result?.rows)throw Error()
          data.value=result
          if(key.value&&!selected.value)hide()
        }catch{error.value='读取签到状态失败，请刷新重试'}
        finally{
          busy.value=false
          if(!stopped&&all.value.some(x=>x.running))timer=setTimeout(refresh,2200)
        }
      }
      onMounted(refresh)
      onUnmounted(()=>{stopped=true;clearTimeout(timer)})
      function settings(index=0){nextSection=index;emit('switch')}
      function show(type,r){
        key.value=r?.key||'';modal.value=type
        date.value='';range.value=30;filter.value='all';view.value='logs';page.value=1
        dialog.value.showModal()
        dialog.value.scrollTop=0
      }
      function hide(){dialog.value?.close();modal.value='';key.value=''}
      function choose(day){date.value=day;view.value='logs';filter.value='all'}
      async function act(r,action){
        if(posting.value||r.running)return
        posting.value=true
        try{
          const {site,aid,uid,wheel}=r
          const res=await p.api.post(root+'account_action',{site,aid,uid,action,wheel})
          hide()
          if(!res?.success){error.value=res?.message||'未能启动任务，请刷新';return}
          await refresh()
        }catch{hide();error.value='未收到任务确认，请刷新后核对状态'}
        finally{posting.value=false}
      }
      return {data,error,busy,posting,status,site,rows,all,cards,selected,modal,dialog,records,date,
        range,view,filter,page,pages,refresh,settings,show,hide,choose,act,siteIndex}
    }
  }
  /*CONFIG_SETUP*/
  return {Page,Config}
}

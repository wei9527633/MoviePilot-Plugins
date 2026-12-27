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
    find:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6',
    done:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM8 12l3 3 5-6',
    wait:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2',
    alert:'M12 3 2 20h20L12 3ZM12 9v4m0 3v.2',
    text:'M4 6h16M4 12h16M4 18h10',
    close:'M5 5l14 14M19 5L5 19',
    refresh:'M20 5v6h-6M20 11a8 8 0 1 0-2 7',
    tune:'M3 6h5m4 0h9M3 12h10m4 0h4M3 18h3m4 0h11M8 4v4M17 10v4M6 16v4',
    Movie:'M3 5h18v14H3zM7 5v14M17 5v14M3 10h4m10 0h4M3 14h4m10 0h4',
    Series:'M3 6h18v13H3zM8 22h8M8 2l4 4 4-4',
    Season:'M3 9h18v12H3zM5 5h14M8 2h8',
    Episode:'M3 5h18v14H3zM10 9l5 3-5 3z',
    library:'M3 4v16m5-16v16m5-15 5 15M3 8h5M3 17h5M15 9l4-1 3 10-4 2',
  }
  const Glyph = ({name})=>h('svg',{class:'icon',viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':name==='close'?2.2:1.8,'stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true'},[h('path',{d:paths[name]})])
  const props = ['api','pluginId','initialConfig','show_switch']
  const emits = ['layout','close','save','switch']
  const unwrap = x => x && typeof x.success === 'boolean' && 'data' in x && x.success ? x.data : x
  const root = 'plugin/MetaRefresh/'
  const states={queued:'等待提交',sending:'正在提交',verify:'待复核',uncertain:'结果待核验',complete:'已复核补齐',
    missing:'待补全',protected:'受保护',review:'待确认',failed:'失败',cancelled:'已取消'}
  const labels={Movie:'电影',Series:'剧集',Episode:'单集',Season:'季'}
  const time=ts=>ts?new Date(ts*1000).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}):'—'
  const Page={
    props,emits,components:{Style,Glyph},render:/*Page*/,
    setup(p,{emit}){
      emit('layout',{maxWidth:'72rem'})
      const info=ref(),busy=ref(false),error=ref(''),note=ref(''),posting=ref(false)
      const dialog=ref(),modal=ref(''),item=ref(),mode=ref('missing'),ticket=ref(),accept=ref(false)
      const tab=ref(0),group=ref('missing'),page=ref(1),query=ref(''),lib=ref(''),historyPage=ref(1)
      const chosen=ref([]), pickable=r=>!['protected','complete','queued','verify','uncertain','sending'].includes(r.state)
      const available=computed(()=>info.value?.rows.filter(pickable).map(r=>r.id)||[])
      const queue=computed(()=>['queued','verify','sending','uncertain','events'].reduce((n,k)=>n+(info.value?.counts[k]||0),0))
      const report=computed(()=>info.value?.report||{})
      const panels=['缺项清单','任务记录','媒体库','处理队列']
      const cards=computed(()=>{
        const c=info.value.counts
        return [['最近检查',report.value.scanned?.toLocaleString('zh-CN')??'—','本轮缺项 '+(report.value.missing??'—'),'all',''],
          ['待处理',['missing','review','failed','protected','cancelled'].reduce((n,k)=>n+(c[k]||0),0),'含受保护与待确认','missing','warn'],
          ['占位标题',c.titles||0,info.value.auto_episode?'Emby 单集自动处理':'覆盖文字需确认','titles','purple'],['已复核补齐',c.complete||0,'保留期内最新结果','complete','green']]
      })
      const all=computed({get:()=>available.value.length>0&&available.value.every(x=>chosen.value.includes(x)),
        set:v=>{chosen.value=v?[...new Set([...chosen.value,...available.value])]:chosen.value.filter(x=>!available.value.includes(x))}})
      let timer,seq=0,closed=false
      async function read(){
        clearTimeout(timer)
        const id=++seq
        busy.value=true
        try{
          const result=unwrap(await p.api.get(root+'dashboard',{params:{group:tab.value===3?'active':group.value,
            lib:lib.value,query:query.value,page:page.value}}))
          if(id!==seq)return
          if(!result?.counts)throw Error()
          info.value=result;page.value=result.page
          if(!result.progress&&note.value.startsWith('已经启动'))note.value=''
          if(result.history.length<=(historyPage.value-1)*10)historyPage.value=1
        }catch{error.value='读取状态失败，请重试'}
        finally{
          if(id===seq){
            busy.value=false
            if(!closed&&(info.value?.progress||queue.value>0))timer=setTimeout(read,info.value.progress?2000:8000)
          }
        }
      }
      onMounted(read)
      onUnmounted(()=>{closed=true;clearTimeout(timer)})
      function switchTab(i,g='missing'){
        tab.value=i;group.value=g;page.value=historyPage.value=1;lib.value=query.value='';read()
      }
      function search(){page.value=1;clearTimeout(timer);timer=setTimeout(read,260)}
      function show(kind,r){
        modal.value=kind;item.value=r;accept.value=false
        dialog.value.showModal()
      }
      function hide(){dialog.value.close();modal.value=''}
      async function act(action,args={}){
        if(posting.value)return
        error.value=note.value='';posting.value=true
        try{
          const r=await p.api.post(root+'action',{action,...args})
          if(!r?.success){hide();error.value=r?.message||'操作未完成';return}
          if(action==='preview'){ticket.value=r;show('plan');return}
          hide()
          if(action==='enqueue'){
            chosen.value=[];mode.value='missing';note.value='已加入队列，提交后会再读取媒体库，核对实际补全结果'
            switchTab(3);return
          }
          if(action==='audit'||action==='run'){
            chosen.value=[];note.value='已经启动，进度与检查结果会自动更新'
            tab.value=0;page.value=1;group.value='missing';query.value=lib.value=''
          }else note.value='操作已受理'
          await read()
        }catch{hide();error.value='未收到确认，请刷新并核对任务状态'}
        finally{posting.value=false}
      }
      const confirm=()=>{
        const op=modal.value
        if(op==='plan')return act('enqueue',{ticket:ticket.value.ticket,confirm:ticket.value.risk?'overwrite':''})
        return act(op,{confirm:op,key:item.value?.key,server:op==='plex'?item.value:''})
      }
      const inspectLib=r=>{tab.value=0;group.value='missing';page.value=1;query.value='';lib.value=r.key;read()}
      return {info,busy,error,note,posting,dialog,modal,item,mode,ticket,accept,tab,group,page,query,lib,historyPage,
        chosen,pickable,available,queue,report,panels,cards,all,read,switchTab,search,show,hide,act,confirm,inspectLib,
        states,labels,time}
    }
  }
  /*CONFIG_SETUP*/
  return {Page,Config}
}

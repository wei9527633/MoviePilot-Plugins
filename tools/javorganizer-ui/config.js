  const preview = /*PREVIEW*/
  const groups=[
    ['基础设置','tune',['base','naming']],
    ['入库管理','ingest',['ingest']],
    ['刮削管理','translate',['scrape_ai']],
    ['媒体美化','artwork',['artwork_sub']],
    ['自动任务','calendar',['mteam','offline','external']],
    ['实用工具','tools',['tools']]
  ]
  const names={base:'常规',naming:'输出命名',ingest:'入库管理',scrape_ai:'刮削与翻译',artwork_sub:'封面与字幕',mteam:'馒头与删种',offline:'115 批量离线',external:'外部联动',tools:'手动工具'}
  const basic={
    base:['enabled','target_115_root','dest_on_exists','dest_replace_dirs','replace_delete_verified','preserve_suffix','mirror_local_media','use_mp_proxy'],
    ingest:['target_storage','cloud115_same_account','qb_downloaders','watch_local_dirs','local_transfer_mode','local_watch_enabled','cloud115_watch_dirs','cloud115_enabled','cloud115_mode','cloud115_clean_empty'],
    scrape_ai:['ai_provider','sakura_worker','ai_model','ai_api_key','ai_base_url','plot_translate_mode','dict_pack_enabled'],
    mteam:['mteam_enabled','mteam_min_free_gb','mteam_keyword','mteam_interval','mteam_batch_limit','mteam_only_free','qb_limit_115_upload','qb_auto_delete_enabled','qb_auto_delete_delay'],
    external:['emby_refresh_enabled','webhook_url','tg_bot_enabled','tg_bot_token','tg_bot_chat_ids'],
    tools:['manual_rescrape_dir','manual_rescrape_number','manual_rescrape_in_place','manual_rescrape_refresh_artwork','manual_rescrape_on_exists','manual_rescrape_run_once','maintenance_action','maintenance_ids','maintenance_number','maintenance_before','maintenance_run','quota_alert','quota_resume','daily_summary']
  }
  const flatten = nodes => (nodes||[]).flatMap(n=>[n,...flatten(n.content)])
  const Config={
    props,emits,components:{Style,Picture,Glyph},render:/*Config*/,
    setup(p,{emit}){
      emit('layout',{maxWidth:'64rem'})
      const model=reactive(JSON.parse(JSON.stringify(p.initialConfig||{})))
      const mappings=ref([])
      const tabs=ref({}), group=ref(0), sub=ref('base'), advanced=ref(false), loading=ref(true)
      const error=ref(''), saveError=ref(''), ready=ref(false), uploading=ref(false), confirming=ref(false)
      const checks=testTools(p.api)
      async function init(){
        loading.value=true;error.value='';saveError.value=''
        try{
          const result=unwrap(await p.api.get('plugin/form/'+p.pluginId))
          if(!result?.conf || !result?.model)throw Error()
          const windows=flatten(result.conf).filter(n=>n.component==='VWindowItem')
          for(const w of windows)tabs.value[w.props.value.replace(/_tab$/,'')]=w.content
          if(!Object.keys(names).every(k=>tabs.value[k]?.length))throw Error()
          for(const [k,v] of Object.entries(result.model)){
            if(!Object.hasOwn(model,k))model[k]=v&&typeof v==='object'?JSON.parse(JSON.stringify(v)):v
          }
          mappings.value=String(model.dest_replace_dirs??model.mteam_ltx_dirs??result.model.dest_replace_dirs??'').split('\n').filter(x=>x.trim()).map(x=>x.split('=>').map(v=>v.trim()))
          ready.value=true
        }catch{error.value='设置加载不完整，已阻止保存。请刷新后重试。'}
        finally{loading.value=false}
      }
      onMounted(init)
      const sources=computed(()=>Object.keys(model).filter(k=>k.startsWith('src_') && model[k]).map(k=>k.slice(4)))
      const main=ref(null),keyword=ref(''), highlight=ref('')
      const matches=computed(()=>{
        const q=keyword.value.trim().toLowerCase()
        if(!q)return []
        const found=new Map()
        function visit(nodes,i,sub,panel){
          for(const node of nodes||[]){
            const key=node.props?.model, label=node.props?.label
            if(label && key && !key.startsWith('_') && [label,key,names[sub],groups[i][0]].some(s=>s.toLowerCase().includes(q))){
              found.set(key,{key,label,i,sub,panel})
            }
            if(node.component==='VExpansionPanels'){
              node.content.forEach((child,index)=>visit(child.content,i,sub,{key,index}))
            }else visit(node.content,i,sub,panel)
          }
        }
        groups.forEach((g,i)=>g[2].forEach(sub=>visit(tabs.value[sub],i,sub)))
        return [...found.values()]
      })
      async function jump(hit){
        keyword.value=''
        select(hit.i,hit.sub)
        advanced.value=true
        if(hit.panel){
          const {key,index}=hit.panel
          model[key]=[...new Set([...(Array.isArray(model[key])?model[key]:[]),index])]
        }
        highlight.value=hit.key
        await Vue.nextTick()
        requestAnimationFrame(()=>main.value?.querySelector('.jo-highlight')?.scrollIntoView({block:'center'}))
      }
      function select(i,key){
        highlight.value=''
        group.value=i;sub.value=key||groups[i][2][0];checks.results.value=[]
        main.value?.scrollTo(0,0)
      }
      const fields=computed(()=>{
        const nodes=tabs.value[sub.value]||[]
        if(advanced.value||!basic[sub.value])return nodes
        const items=flatten(nodes)
        const hidden=model.dest_on_exists!=='verified_replace'?new Set(['dest_replace_dirs','replace_delete_verified']):new Set()
        return [{component:'VRow',content:basic[sub.value].filter(k=>!hidden.has(k)||highlight.value===k).map(k=>items.find(n=>n.props?.model===k)).filter(Boolean)
          .map(n=>({component:'VCol',props:{cols:12,md:n.component==='VTextarea'?12:6},content:[n]}))}]
      })
      let upload=0
      function readFile(value){
        const id=++upload
        const file=Array.isArray(value)?value[0]:value
        model.batch_offline_upload_name='';model.batch_offline_upload_b64='';model._bo_upload_tip=''
        uploading.value=false
        if(!file)return
        if(file.size>20*1024*1024){model._bo_upload_tip='文件超过 20 MB';return}
        uploading.value=true
        const reader=new FileReader()
        reader.onload=()=>{
          if(upload!==id)return
          model.batch_offline_upload_name=file.name
          model.batch_offline_upload_b64=String(reader.result).split(',')[1]
          model._bo_upload_tip='已读取 '+file.name+'，保存后导入'
          uploading.value=false
        }
        reader.onerror=()=>{if(upload===id){uploading.value=false;model._bo_upload_tip='文件读取失败'}}
        reader.readAsDataURL(file)
      }
      function field(node){
        const attr={...node.props}
        const type=node.component
        const children=()=>node.text||node.content?.map(field)
        const key=attr.model
        if(key){
          if(highlight.value===key)attr.class=[attr.class,'jo-highlight']
          delete attr.model
          attr.modelValue=model[key]
          attr['onUpdate:modelValue']=v=>{model[key]=v}
        }
        if(!key&&node.content?.some(c=>c.props?.model==='replace_delete_verified')&&model.dest_on_exists!=='verified_replace'){
          return highlight.value==='replace_delete_verified'?h('p',{class:'jo-highlight'},'先在「自动整理目标已存在处理」中选择「同番号验证后替换」'):null
        }
        if(key==='replace_delete_verified'&&model.dest_on_exists!=='verified_replace'){
          return highlight.value===key?h('p',{class:'jo-highlight'},'先在「自动整理目标已存在处理」中选择「同番号验证后替换」'):null
        }
        if(key==='dest_replace_dirs'){
          if(model.dest_on_exists!=='verified_replace')return highlight.value===key?h('p',{class:'jo-highlight'},'先在「自动整理目标已存在处理」中选择「同番号验证后替换」'):null
          return h('div',{class:['jo-map',attr.class]},[
            h('b','自定义替换目录'),
            h('p','适用于所有自动来源，仅替换下列目录中的同番号影片。按首条匹配决定去向。填写完整路径或相对破解分区上级的目录名。LTX 新版跳过不匹配的旧字幕。需通过附件与 Emby 播放来源核验，按下方清理开关删除或归档旧版。'),
            ...mappings.value.map((pair,i)=>h('div',{class:'jo-pair',key:i},[
              ...['旧目录','新版入库目录'].map((label,j)=>h(resolveComponent('VTextField'),{
                label, density:'compact', variant:'outlined', hideDetails:true, modelValue:pair[j]||'',
                'onUpdate:modelValue':v=>{pair[j]=v||''}})),
              h('button',{type:'button',onClick:()=>mappings.value.splice(i,1)},'移除')
            ])),
            h('button',{type:'button',onClick:()=>mappings.value.push(['',''])},'＋ 添加目录规则')
          ])
        }
        if(type==='VFileInput'){
          attr['onUpdate:modelValue']=readFile
          attr.hint=model._bo_upload_tip||'上传不超过 20 MB 的 txt 或 zip'
        }
        if(type==='VCard'&&attr.onClick){
          const id=attr.onClick.match(/watermark_style = '([^']+)'/)?.[1]
          attr.onClick=()=>{if(id)model.watermark_style=id}
          attr.color=(model.watermark_style||'pill_row')===id?'primary':undefined
        }
        if(type==='VImg' && attr.src?.includes('watermark_preview')){
          const style=attr.src.match(/style=([^&]+)/)?.[1]
          const params=new URLSearchParams({style,position:model.watermark_position||'top_left',font:model.watermark_font||'pmzd',custom_font:model.watermark_custom_font||'',crack_model:model.watermark_crack_model===false?'0':'1'})
          return h(Picture,{api:p.api,url:root+'watermark_preview?'+params,alt:style})
        }
        if(type==='VAlert' && attr.type==='primary'){
          delete attr.type
          attr.color='primary'
        }
        if(type==='VAlert'&&attr.text?.startsWith('{{')){
          const payload=attr.text.match(/const s = (\{.*?\}); const m =/)
          attr.text=payload?preview(model,JSON.parse(payload[1])):'预览暂不可用'
        }
        if(type.startsWith('V')){
          const component=resolveComponent(type)
          return h(component,attr,node.content||node.text?{default:children}:undefined)
        }
        return h(type,attr,children())
      }
      const Fields=()=>fields.value.map(field)
      const actions=computed(()=>{
        const runs=flatten(Object.values(tabs.value).flat()).filter(n=>{
          const k=n.props?.model
          return k && (/(_run_once|_now)$/.test(k)||k==='maintenance_run'||k==='manual_retry_pending_uploads') && model[k]===true
        }).map(n=>n.props.label)
        if(model.batch_offline_upload_b64)runs.push('上传离线文件 '+model.batch_offline_upload_name)
        if(model.batch_offline_action && model.batch_offline_action!=='none')runs.push('115 离线队列 · '+({start:'启动',import:'导入',pause:'暂停',reset:'重置'}[model.batch_offline_action]||model.batch_offline_action))
        if(model.quota_resume&&!p.initialConfig.quota_resume)runs.push('允许自动续传之前暂停的额度任务')
        if(model.dest_on_exists==='verified_replace'&&p.initialConfig.dest_on_exists!=='verified_replace')runs.push('允许所有自动整理来源按目录规则替换同番号影片')
        if(model.dest_on_exists==='verified_replace'&&model.replace_delete_verified&&(!p.initialConfig.replace_delete_verified||p.initialConfig.dest_on_exists!=='verified_replace'))runs.push('播放来源和附件核验通过后删除旧片与旧镜像，本地旧片不可恢复')
        return runs
      })
      function save(){
        if(!ready.value||uploading.value)return
        saveError.value=''
        const pairs=mappings.value.map(p=>p.map(v=>v.trim()))
        const normalize=x=>x.replace(/\/+$/,'')
        const roots=[...new Set(pairs.flat().map(normalize))]
        const invalid=!pairs.length||pairs.some(p=>p.length!==2||p.some(v=>!normalize(v)||v.includes('=>')||v.split('/').includes('..')||v==='.'))||
          new Set(pairs.map(p=>normalize(p[0]))).size!==pairs.length||roots.some(a=>roots.some(b=>b.startsWith(a+'/')))
        if(model.dest_on_exists==='verified_replace'&&invalid){
          saveError.value='请检查替换目录，不能留空、重复、嵌套或含上级路径';confirming.value=false;return
        }
        if(!invalid)model.dest_replace_dirs=pairs.map(p=>p.join(' => ')).join('\n')
        delete model.mteam_ltx_dirs
        delete model.mteam_replace_ltx
        if(actions.value.length&&!confirming.value){confirming.value=true;return}
        confirming.value=false
        emit('save',JSON.parse(JSON.stringify(model)))
      }
      return {main,keyword,matches,jump,model,groups,sub,names,group,select,advanced,basic,Fields,loading,error,saveError,ready,init,uploading,
        confirming,save,actions,sources,...checks}
    }
  }

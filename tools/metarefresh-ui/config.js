  const Config={
    props,emits,components:{Style,Glyph},render:/*Config*/,
    setup(p,{emit}){
      emit('layout',{maxWidth:'68rem'})
      const model=reactive({}), panels=ref([]), group=ref(0), lib=ref(''), dialog=ref()
      const ready=ref(false),error=ref(''),warning=ref('')
      const sections=['服务器与媒体库','扫描计划','补全规则','队列与重试','通知与维护']
      const byKey={}
      function index(n){
        if(n.props?.model)byKey[n.props.model]=n
        n.content?.forEach(index)
      }
      async function load(){
        error.value=''
        try{
          const r=unwrap(await p.api.get('plugin/form/'+p.pluginId))
          const items=r?.conf?.[0]?.content
          if(items?.length!==5||!r.model||!Object.keys(p.initialConfig||{}).length)throw Error()
          Object.assign(model,JSON.parse(JSON.stringify({...r.model,...p.initialConfig})))
          model.library_rules ||= {}
          if(model.meta_refresh_mode==='full'){
            warning.value='旧版自动全量覆盖已改为安全补缺，覆盖操作请在缺项清单单独确认。'
            model.meta_refresh_mode='missing'
          }
          items.forEach(index)
          panels.value=items
          ready.value=true
        }catch{error.value='无法完整加载设置，请重新读取'}
      }
      onMounted(load)
      const search=useSettingsSearch(panels,group)
      function field(n,target=model,override=''){
        const type=n.component, attr={...n.props},key=override||attr.model
        if(key){
          attr['data-field']=key
          delete attr.model
          attr.modelValue=target[key]
          attr['onUpdate:modelValue']=v=>{target[key]=v}
          if(type==='VSwitch')delete attr.variant
        }
        search.bindPanel(n,attr)
        const children=()=>n.content?n.content.map(c=>field(c)):n.text
        return type.startsWith('V')?h(resolveComponent(type),attr,n.content||n.text?{default:children}:undefined):h(type,attr,children())
      }
      const Fields=()=>field(panels.value[group.value])
      const PerLibrary=()=>{
        const r=model.library_rules[lib.value]
        if(!r)return null
        return [field(byKey.meta_refresh_mode,r,'mode'),field(byKey.refresh_placeholder_episode_title,r,'titles'),
          field(byKey.missing_check_fields,r,'fields')]
      }
      function toggle(){
        if(model.library_rules[lib.value])delete model.library_rules[lib.value]
        else model.library_rules[lib.value]={mode:model.meta_refresh_mode,fields:[...model.missing_check_fields],titles:model.refresh_placeholder_episode_title}
      }
      function save(){
        if(!ready.value)return
        const invalid=Object.entries(byKey).find(([k,n])=>n.props.type==='number'&&
          (model[k]===''||!Number.isInteger(+model[k])||+model[k]<n.props.min||+model[k]>n.props.max))
        if(invalid){warning.value='请检查 '+invalid[1].props.label;return}
        if(!model.item_types?.length||!model.missing_check_fields?.length||
           Object.values(model.library_rules).some(r=>!r.fields?.length)){
          warning.value='条目类型与检查字段至少选择一项，请同时检查分库规则';return
        }
        if(model.meta_refresh_run_once&&!dialog.value.open){dialog.value.showModal();return}
        dialog.value.close()
        emit('save',JSON.parse(JSON.stringify(model)))
      }
      return {...search,ready,error,group,model,lib,sections,byKey,Fields,PerLibrary,toggle,dialog,warning,save,load}
    }
  }

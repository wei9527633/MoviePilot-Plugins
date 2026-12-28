  const Config={
    props,emits,components:{Style,Glyph,Snapshot},render:/*Config*/,
    setup(p,{emit}){
      emit('layout',{maxWidth:'67rem'})
      const model=reactive({}), panels=ref([]), group=ref(nextSection), showCloud=ref(false)
      nextSection=0
      const error=ref(false), confirm=ref(), ready=ref(false)
      async function load(){
        error.value=false
        try{
          const result=unwrap(await p.api.get('plugin/form/'+p.pluginId))
          const items=result?.conf?.[0]?.content
          if(items?.length!==sections.length||!result?.model||!Object.keys(p.initialConfig||{}).length)throw Error()
          Object.assign(model,JSON.parse(JSON.stringify({...result.model,...p.initialConfig})))
          panels.value=items
          ready.value=true
        }catch{error.value=true}
      }
      onMounted(load)
      const search=useSettingsSearch(panels,group)
      function field(node){
        const attr={...node.props}, type=node.component, k=attr.model
        if(k){
          attr['data-field']=k
          delete attr.model
          attr.modelValue=model[k]
          attr['onUpdate:modelValue']=v=>{model[k]=v}
          if(k.endsWith('_cookie'))attr.type='password'
        }
        search.bindPanel(node,attr)
        const children=()=>node.content?node.content.map(field):node.text
        return type.startsWith('V')?h(resolveComponent(type),attr,node.content||node.text?
          {default:children}:undefined):h(type,attr,children())
      }
      const Fields=()=>field(panels.value[group.value])
      const changes=computed(()=>Object.entries(model).filter(([k,v])=>v&&(
        /_manual_|^sehuatang_edit_|^dian115_extra_delete_/.test(k)||k==='dian115_run_once')))
      function save(){
        if(!ready.value)return
        if(changes.value.length&&!confirm.value.open){confirm.value.showModal();return}
        confirm.value.close()
        emit('save',JSON.parse(JSON.stringify(model)))
      }
      return {...search,model,sections,group,Fields,error,ready,load,confirm,save,showCloud}
    }
  }

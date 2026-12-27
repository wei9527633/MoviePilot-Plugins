  // Search the form schema only. Never index current values or credential hints.
  function useSettingsSearch(panels,group){
    const term=ref(''), container=ref(), opened=reactive(new Map())
    const fields=computed(()=>{
      const result=[]
      panels.value.forEach((panel,index)=>{
        function walk(node,branch){
          const {model:key,label}=node.props||{}
          if(key&&label)result.push({key,label,index,branch})
          node.content?.forEach((child,i)=>{
            const next=node.component==='VExpansionPanels'
              ? {node,value:child.props?.value??i,multiple:!!node.props?.multiple,number:node.content.length>1?i+1:0,parent:branch} : branch
            walk(child,next)
          })
        }
        walk(panel)
      })
      return result
    })
    const hits=computed(()=>fields.value.filter(f=>f.label.toLowerCase().includes(term.value.trim().toLowerCase())))
    function bindPanel(node,attr){
      if(node.component!=='VExpansionPanels')return
      attr.modelValue=opened.get(node)
      attr['onUpdate:modelValue']=v=>opened.set(node,v)
    }
    async function jump({key,index,branch}){
      group.value=index
      term.value=''
      for(let b=branch;b;b=b.parent){
        opened.set(b.node,b.multiple?[...new Set([...(opened.get(b.node)||[]),b.value])]:b.value)
      }
      await Vue.nextTick()
      const el=Array.from(container.value?.querySelectorAll('[data-field]')||[]).find(e=>e.dataset.field===key)
      if(!el)return
      el.scrollIntoView({block:'center'})
      el.classList.add('found')
      setTimeout(()=>el.classList.remove('found'),2400)
    }
    return {term,container,hits,jump,bindPanel}
  }

// MoviePilot supplies Vue 3 through its federation loader. Compile templates ahead of time.
const {compile} = require('@vue/compiler-dom')
const fs = require('node:fs')
const read = path => fs.readFileSync(path, 'utf8')
const folder = '../../plugins.v3/customsitelogin/ui'
let source = read('entry.js').replace('/*CSS*/', () => JSON.stringify(read('style.css')))
source = source.replace('/*CONFIG_SETUP*/',()=>read('config.js'))
for (const key of ['Page', 'Config', 'Snapshot']) {
  const {code} = compile(read(key + '.html'), {mode:'function', prefixIdentifiers:true})
  source = source.replace('/*'+key+'*/', () => '(function(){'+code+'})()')
}
fs.mkdirSync(folder,{recursive:true})
fs.writeFileSync(folder+'/remoteEntry.js', '// Built by tools/customsitelogin-ui/build.cjs\n'+source)

// MoviePilot supplies Vue 3 through its federation loader. Compile templates ahead of time.
const {compile} = require('@vue/compiler-dom')
const fs = require('node:fs')
const read = path => fs.readFileSync(path, 'utf8')
const folder = '../../plugins.v3/customsitelogin/ui'
const version = JSON.parse(read('../../package.v3.json')).CustomSiteLogin.version
const logo = read('../../icons/customsitelogin-v2.svg')
const css = read('../dashboard/style.css') + read('style.css')
let source = read('entry.js').replace('/*CSS*/', () => JSON.stringify(css))
source = source.replace('/*CONFIG_SETUP*/',()=>read('../dashboard/search.js') + read('config.js'))
for (const key of ['Page', 'Config', 'Snapshot']) {
  const {code} = compile(read(key + '.html').replace('<!--MARK-->', logo).replace('<!--VERSION-->', version), {mode:'function', prefixIdentifiers:true})
  source = source.replace('/*'+key+'*/', () => '(function(){'+code+'})()')
}
fs.mkdirSync(folder,{recursive:true})
fs.writeFileSync(folder+'/remoteEntry.js', '// Built by tools/customsitelogin-ui/build.cjs\n'+source)

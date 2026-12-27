// MoviePilot supplies Vue 3 through its federation loader. Compile templates ahead of time.
const {compile} = require('@vue/compiler-dom')
const fs = require('node:fs')
const read = path => fs.readFileSync(path, 'utf8')
const folder = '../../plugins.v3/javorganizer/ui'
let source = read('entry.js').replace('/*CSS*/', () => JSON.stringify(read('style.css')))
source = source.replace('/*CONFIG_SETUP*/',()=>read('config.js'))
for (const key of ['Page', 'Config']) {
  const logo = read('../../icons/javorganizer-v2.svg')
  const {code} = compile(read(key + '.html').replace('<!--MARK-->',logo), {mode:'function', prefixIdentifiers:true})
  source = source.replace('/*'+key+'*/', () => '(function(){'+code+'})()')
}
source = source.replace('/*PREVIEW*/',()=>require('node:child_process').execFileSync('python3',['preview.py'],{encoding:'utf8'}))
fs.mkdirSync(folder,{recursive:true})
fs.writeFileSync(folder+'/remoteEntry.js', '// Built by tools/javorganizer-ui/build.cjs\n'+source)

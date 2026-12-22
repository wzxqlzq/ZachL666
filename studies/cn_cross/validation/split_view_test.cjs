// Offline DOM smoke test for the generated fragment and all 384 selections.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const vm=require('node:vm')
const text=fs.readFileSync(process.argv[2],'utf8')
assert(text.length<1000000 && !text.includes('__SPLIT_DATA__'))
const data=JSON.parse(text.match(/id="atr-data">([^<]*)<\/script>/)[1])
class Element {
  constructor(){this.children=[];this.attributes={};this.events={}}
  append(x){this.children.push(x)}
  setAttribute(k,v){this.attributes[k]=v}
  addEventListener(k,v){this.events[k]=v}
  querySelector(k){assert(dom[k.slice(1)]);return dom[k.slice(1)]}
}
const dom=Object.fromEntries([...text.matchAll(/\bid="([^"]+)"/g)].map(match=>[match[1],new Element()]))
dom['atr-pool'].value='D'
dom['atr-data'].textContent=JSON.stringify(data)
let last
const window=new Element()
window.openai={setWidgetState:async s=>{last=s}}
vm.runInNewContext(text.split('<script>')[1].split('</script>')[0],{window,document:{getElementById:id=>dom[id],createElement:()=>new Element()}})
let passed=0
for (const k of 'ABCDEF'){
  dom['atr-pool'].value=k
  dom['atr-pool'].events.change()
  const valid=Object.entries(data[k]).filter(([key,r])=>key.startsWith('G')&&r[7])
  assert(valid.length)
  dom['atr-best'].events.click()
  assert.equal(Math.max(...valid.map(x=>x[1][0])),data[k][last.modelContent.code][0])
  for (let y=0;y<64;y++){
    const code='G'+y.toString(2).padStart(6,'0')
    for(let axis=0;axis<6;axis++)dom['atr-params'].children[Math.floor(axis/2)].children[1+axis%2].children[0].children[+code[axis+1]].events.click()
    assert.equal(last.modelContent.code,code)
    assert.equal(last.modelContent.pool,k)
    assert(dom['atr-values'].innerHTML.includes(data[k][code][0].toFixed(3)))
    assert.equal(dom['atr-variants'].innerHTML.match(/<tr>/g).length,7)
    assert(!dom['atr-variants'].innerHTML.match(/undefined|NaN/))
    assert(dom['atr-variants'].innerHTML.includes(data[k]['N'+code[1]+code[3]+code[5]][0].toFixed(3)))
    passed++
  }
}
window.events['openai:set_globals']({detail:{globals:{widgetState:{modelContent:{pool:'C',code:'G001100'}}}}})
assert(dom['atr-code'].textContent.startsWith('G001100'))
console.log('Checked parameter selections and single-entry references',passed)


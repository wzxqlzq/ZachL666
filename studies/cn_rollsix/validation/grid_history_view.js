const fs=require('fs'), vm=require('vm'), assert=require("assert")
const doc=fs.readFileSync(process.argv[2],"utf8")
const code=doc.split("<script>")[1].split("</script>")[0]
const tags={}
function Option(name,value){this.value=value}
for(const [id,value] of Object.entries({s:'through',w:'all',h:'intraday',g:'',sort:'total',cards:'',detail:'',annual:'',rows:'',subtitle:''})){
    tags[id]={value,options:[],add(e){this.options.push(e.value)}}
}
const context={document:{getElementById:id=>tags[id]},Option}
vm.createContext(context)
vm.runInContext(code,context)
let count=0
for(const w of ['all','new','overlap','decade'])for(const s of (w==='all'?['through','touch','half']:['through']))
for(const h of ['intraday','auction','guard02'])for(const key of ['total','drawdown','net_base','sharpe','equiv']){
    Object.assign(tags.w,{value:w})
    tags.s.value=s
    tags.h.value=h
    tags.sort.value=key
    tags.g.value=''
    tags.w.onchange()
    assert.equal(tags.rows.innerHTML.split('<tr ').length,40)
    assert(!/NaN|undefined|null|Infinity/.test(tags.rows.innerHTML+tags.detail.innerHTML+tags.cards.innerHTML+tags.annual.innerHTML))
    count++
}
for(const g of tags.g.options){
    tags.g.value=g
    tags.g.onchange()
    assert(tags.rows.innerHTML.split('<tr ').length>5)
}
tags.g.value=''
tags.rows.onclick({target:{closest:()=>({dataset:{key:'fixed'}})}})
assert(tags.detail.innerHTML.includes('固定等差'))
console.log('Display checks',count,'full views,',tags.g.options.length,'groups, row selection')
tags.w.value='new'
tags.s.value='touch'
tags.w.onchange()
assert.equal(tags.s.value,'through')
assert(tags.s.disabled)
assert(tags.annual.innerHTML.includes('2010'))
assert(!tags.annual.innerHTML.includes('>2020<'))
tags.w.value='all'
tags.w.onchange()
assert(!tags.s.disabled)
assert(tags.annual.innerHTML.includes('2020'))

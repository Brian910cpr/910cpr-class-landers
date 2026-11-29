const assert=require('node:assert/strict');
const {test}=require('node:test');
const {catalog,estimate}=require('../docs/assets/group-training-quotes.js');
const planning=require('../data/config/group-booking-windows.json');
const cost=(hash,key,people,...adds)=>estimate(catalog['#group-'+hash][key],people,new Set(adds))?.total;
test('Heartsaver options all total $350 + $30 per person and optional $100 once',()=>{
  for(const k of ['cpr','fa-total','fa-basic','fa-only']){
    assert.equal(cost('heartsaver',k,10),650);
    assert.equal(cost('heartsaver',k,10,'bloodborne'),750);
  }
  assert.equal(planning.heartsaver.windowMinutes,360);
});
test('Family & Friends has a flat fee and optional per-person book',()=>{
  assert.equal(cost('family-cpr','practice',''),350);
  assert.equal(cost('family-cpr','practice',10,'book'),390);
  assert.equal(cost('family-cpr','practice','','book'),undefined);
  assert.equal(planning['family-cpr'].windowMinutes,240);
});
test('ARC and HSI rates keep programs and manuals distinct',()=>{
  assert.deepEqual(['inperson','blended','challenge'].map(k=>cost('arc',k,10,'manual')),[1000,600,600]);
  assert.deepEqual(['inperson','blended','challenge'].map(k=>cost('hsi',k,10,'manual','firstaid')),[800,600,500]);
  assert.equal(cost('hsi','blended',10),cost('hsi','blended',10,'firstaid'));
  assert.equal(cost('hsi','inperson',10),600);
  assert.equal(cost('arc','inperson',10),700);
});
test('invalid headcounts never produce per-participant totals',()=>{
  for(const n of ['','0',-1,1.3,10001,'1e3'])assert.equal(cost('heartsaver','cpr',n),undefined);
});

test('on-page options update the request and estimate while keeping existing customer comments',()=>{
  const vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
  class Element {
    constructor(){Object.assign(this,{children:[],listeners:{},value:'',checked:false,textContent:''});}
    addEventListener(k,fn){this.listeners[k]=fn;}
    replaceChildren(...els){this.children=els;this.value=els.find(x=>x.tag==='option')?.value||'';}
    append(...children){this.children.push(...children);}
    querySelectorAll(){return this.children.flatMap(x=>x.children||[]).filter(x=>x.checked);}
  }
  const selectors=Object.fromEntries(['variant','addons','lines','total','large','split','layout'].map(k=>['[data-group-quote-'+k+']',new Element()]));
  const panel=new Element();panel.querySelector=k=>selectors[k];
  const form=new Element();form.querySelector=()=>panel;
  const program=new Element(),headcount=new Element();headcount.value='10';
  form.elements={namedItem:k=>({program,headcount}[k])};
  const location={hash:'#group-heartsaver'},window=new Element();
  const document={querySelector:()=>form,createElement:tag=>Object.assign(new Element(),{tag})};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../docs/assets/group-training-quotes.js'),'utf8'),{document,location,window,Intl});
  const variant=selectors['[data-group-quote-variant]'],addons=selectors['[data-group-quote-addons]'];
  const total=selectors['[data-group-quote-total]'];
  assert.equal(total.textContent,'Estimated total: $650.00');
  variant.value='fa-basic';variant.listeners.change();
  addons.children[0].children[0].checked=true;addons.listeners.change();
  assert.equal(program.value,'AHA Heartsaver First Aid/CPR/AED (Basic)');
  assert.equal(total.textContent,'Estimated total: $750.00');
  const formData=new Map([['comments','Bring equipment upstairs']]);
  form.listeners.formdata({formData});
  assert.match(formData.get('comments'),/Bloodborne Pathogens[\s\S]*\$750\.00[\s\S]*Bring equipment upstairs/);
  headcount.value='16';headcount.listeners.input();
  assert.equal(total.textContent,'Split-group estimated total: $1,280.00');
  const layout=selectors['[data-group-quote-layout]'];
  layout.value='instructor';
  const customRequest=new Map([['comments','Keep all staff together']]);
  form.listeners.formdata({formData:customRequest});
  assert.match(customRequest.get('comments'),/additional instructors.*custom quote[\s\S]*split-group estimate[\s\S]*Keep all staff together/);
  location.hash='#group-acls';window.listeners.hashchange();
  assert.equal(panel.hidden,true);
  assert.equal(program.readOnly,false);
});

test('standard quotes include 15; higher counts add base fees without multiplying per-person materials twice',()=>{
  assert.equal(cost('heartsaver','cpr',15,'bloodborne'),900);
  assert.equal(cost('heartsaver','cpr',16,'bloodborne'),1280);
  assert.equal(cost('family-cpr','practice',16,'book'),764);
  assert.equal(cost('arc','inperson',16,'manual'),1740);
  assert.equal(cost('hsi','blended',16,'firstaid'),1060);
  assert.equal(cost('heartsaver','cpr',24),1420);
  assert.equal(cost('heartsaver','cpr',25),1800);
  assert.equal(cost('family-cpr','practice',25,'book'),1150);
  assert.equal(cost('hsi','challenge',31),1525);
});

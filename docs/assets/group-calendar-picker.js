(function(root,factory){
  const picker=factory();
  if(typeof module==='object'&&module.exports)module.exports=picker;
  else root.GroupCalendarPicker=picker;
})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  const iso = d => d.toISOString().slice(0,10);
  const parseDay = key => /^\d{4}-\d\d-\d\d$/.test(key||'') && Number.isFinite(Date.parse(key)) && iso(new Date(key))===key ? new Date(key) : null;
  const dateLabel=new Intl.DateTimeFormat('en-US',{dateStyle:'full',timeZone:'UTC'});
  const monthLabel=new Intl.DateTimeFormat('en-US',{month:'long',year:'numeric',timeZone:'UTC'});
  function monthOffset(key,by){
    const d=parseDay(key);
    return d && iso(new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+by,1)));
  }
  function monthDates(key){
    const d=parseDay(key);
    if(!d)return [];
    const year=d.getUTCFullYear(),month=d.getUTCMonth();
    const fill=new Date(Date.UTC(year,month,1)).getUTCDay();
    return [...Array(fill).fill(null),...Array.from({length:new Date(Date.UTC(year,month+1,0)).getUTCDate()},(_,n)=>iso(new Date(Date.UTC(year,month,n+1))))];
  }
  function filterSlots(slots,constraints,timeFilters,dayOf,timeOf){
    if(!constraints||!timeFilters)return slots;
    const grouped=new Map();
    for(const slot of slots){
      const date=dayOf(slot.start);
      if(!grouped.has(date))grouped.set(date,{date,startTimes:[]});
      grouped.get(date).startTimes.push({startTime:timeOf(slot.start),slot});
    }
    return timeFilters.filterDates([...grouped.values()],constraints).flatMap(day=>day.startTimes.map(row=>row.slot));
  }
  function mount(host,{onDate,onStart,mode='availability'}){
    const preference=mode==='preference';
    const doc=host.ownerDocument;
    const make=(tag,label,cls)=>{
      const el=doc.createElement(tag);
      if(label)el.textContent=label;if(cls)el.className=cls;return el;
    };
    const button=(label,action)=>{
      const el=make('button',label,'group-calendar-choice');
      el.type='button';el.addEventListener('click',action);return el;
    };
    const datePanel=make('section','','group-calendar-panel');
    const startPanel=make('section','','group-calendar-panel');
    const label=make('strong');
    const prev=button('‹',()=>move(-1));prev.setAttribute('aria-label','Previous month');
    const next=button('›',()=>move(1));next.setAttribute('aria-label','Next month');
    const nav=make('div','','group-calendar-nav');nav.append(prev,label,next);
    const grid=make('div','','group-calendar-grid');
    const times=make('div','','group-calendar-starts');
    datePanel.append(make('h3',preference?'Preferred date':'Calendar'),nav,grid,make('p',preference?'Choose a date to request. These are not confirmed openings.':'Choose a highlighted date to see its start times.','note'));
    startPanel.append(make('h3','Start Times'),times);
    host.replaceChildren(...(preference?[datePanel]:[datePanel,startPanel]));
    let view, data;
    function move(by){view=monthOffset(view,by);drawGrid();}
    function drawGrid(){
      label.textContent=monthLabel.format(parseDay(view));
      prev.disabled=view<=monthOffset(data.minDay,0);
      next.disabled=view>=monthOffset(data.maxDay,0);
      const headings=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].map(d=>make('span',d,'group-calendar-weekday'));
      grid.replaceChildren(...headings,...monthDates(view).map(key=>{
        if(!key)return make('span');
        const date=button(String(Number(key.slice(-2))),()=>{onDate(key);grid.querySelector('[aria-pressed="true"]')?.focus();});
        date.disabled=key<data.minDay||key>data.maxDay||!data.days.has(key);
        const marked=data.days.has(key);
        date.classList.toggle('has-starts',marked);
        date.setAttribute('aria-label',dateLabel.format(parseDay(key))+(preference?', preferred date option':marked?', checked start times':', no start times'));
        date.setAttribute('aria-pressed',String(key===data.selectedDay));return date;
      }));
    }
    return {render(state){
      const dateChanged=data?.selectedDay!==state.selectedDay;
      data=state;
      if(!view || (dateChanged&&state.selectedDay>=state.minDay&&state.selectedDay<=state.maxDay))view=monthOffset(state.selectedDay||state.minDay,0);
      if(view<monthOffset(state.minDay,0)||view>monthOffset(state.maxDay,0))view=monthOffset(state.minDay,0);
      drawGrid();
      if(preference)return;
      times.replaceChildren();
      if(!state.selectedDay){times.append(make('p','Choose a date first.','note'));return;}
      if(!state.starts.length){times.append(make('p','No starts match this date and filters.','note'));return;}
      for(const [part,rows] of [['AM',state.starts.filter(x=>x.time<'12:00')],['PM',state.starts.filter(x=>x.time>='12:00')]]){
        if(!rows.length)continue;
        const column=make('div','','group-calendar-time-column');column.append(make('h4',part));
        for(const row of rows){
          const choice=button(row.label,()=>{onStart(row.time);times.querySelector('[aria-pressed="true"]')?.focus();});
          choice.setAttribute('aria-pressed',String(row.time===state.selectedTime));
          column.append(choice);
        }
        times.append(column);
      }
    }};
  }
  return {monthOffset,monthDates,filterSlots,mount};
});

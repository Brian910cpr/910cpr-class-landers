(() => {
  'use strict';
  const terms = [
  "Quote valid for 15 days from the date prepared.",
  "Availability shown during your visit can change as other registrations are made.",
  "Once a class date is confirmed, paid classes can be reserved well in advance.",
  "To request an invoice, email brian@910cpr.com.",
  "This estimate does not reserve a date or collect payment."
];
  const heading = 'Group Training Estimate';
  const contact = 'Call Brian: 910-395-5193';
  const website = 'brian@910cpr.com  |  910cpr.com/group-training.html';
  const pay = ['Pay. Scheduling TBD.','Ask Brian for a secure payment link if you want to pay before choosing a date.'];
  const easternDate = value => new Intl.DateTimeFormat('en-US',{dateStyle:'medium',timeZone:'America/New_York'}).format(value);
  function pdf(lines) {
    const literal = value => value.replace(/×/g,'x').replace(/[^ -~]/g,'-').replace(/[\\()]/g,'\\$&');
    const wrap = value => value.match(/.{1,81}(?:\s|$)|.{1,81}/g)?.map(x=>x.trim()) || [''];
    let body='BT /F2 33 Tf 56 738 Td (910CPR) Tj /F2 20 Tf 0 -32 Td ('+literal(heading)+') Tj /F2 20 Tf 0 -28 Td ('+literal(contact)+') Tj /F1 10 Tf 0 -20 Td ('+literal(website)+') Tj /F1 11 Tf 0 -15 Td';
    for (const line of [...lines,'',...pay,...terms].flatMap(wrap)) body+=' 0 -21 Td ('+literal(line)+') Tj';
    body+=' ET\n';
    const objects=['<< /Type /Catalog /Pages 2 0 R >>','<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
      '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>',
      '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
      '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>',
      `<< /Length ${body.length} >>\nstream\n${body}endstream`];
    let result='%PDF-1.4\n';
    const offsets=[0];
    objects.forEach((obj,i)=>{offsets.push(result.length);result+=`${i+1} 0 obj\n${obj}\nendobj\n`;});
    const xref=result.length;
    result+=`xref\n0 ${offsets.length}\n0000000000 65535 f \n`;
    for(const offset of offsets.slice(1)) result+=`${String(offset).padStart(10,'0')} 00000 n \n`;
    return result+`trailer\n<< /Size ${offsets.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  }
  function download(lines) {
    const url=URL.createObjectURL(new Blob([pdf(lines)],{type:'application/pdf'}));
    const link=document.createElement('a');
    link.href=url;link.download='910CPR-Group-Training-Estimate.pdf';
    document.body.append(link);link.click();link.remove();
    window.setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function print(lines) {
    const out=document.getElementById('group-quote-printout');
    if (!out) return;
    const node=(tag,t)=>{const el=document.createElement(tag);el.textContent=t;return el;};
    const brand=node('strong','910CPR');brand.className='quote-print-wordmark';
    const phone=node('a',contact);phone.href='tel:+19103955193';phone.className='quote-print-phone';
    out.replaceChildren(brand,node('h1',heading),phone,node('p',website),
      node('hr',''),...[...lines,...pay,...terms].map(line=>node('p',line)));
    document.body.classList.add('group-quote-print');
    const reset = () => document.body.classList.remove('group-quote-print');
    window.addEventListener('afterprint',reset,{once:true});
    try { window.print(); } catch(error) { reset(); throw error; }
  }
  if (typeof module !== 'undefined' && module.exports) module.exports={pdf,easternDate,terms};
  else window.GroupQuoteDocument={download,print,easternDate};
})();

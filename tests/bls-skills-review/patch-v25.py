#!/usr/bin/env python3
"""Surgical public-registration v25 staging patch. No deployment or secret changes.
Pass the directory containing the downloaded v25 public-registration/generic.mjs.
"""
from pathlib import Path
import sys

ROOT=Path(__file__).parent
target=Path(sys.argv[1])
generic=target / "public-registration/generic.mjs"
index=target / "public-registration/index.ts"
helper=target / "public-registration/bls-skills-room-b-proof.mjs"

def replace_once(src, before, after):
    if src.count(before)!=1:
        raise RuntimeError("wrong endpoint revision or already patched: " + before[:90])
    return src.replace(before, after)

old=generic.read_text()
source=replace_once(old,"import {skillsOffers,CONTEXTS} from '../skills-session-reservation/policy.mjs';", """import {skillsOffers,CONTEXTS} from '../skills-session-reservation/policy.mjs';
import {easternInstant} from '../registration-reschedule/policy.mjs';
import {blsSkillsProof,blsSkillsSelection} from './bls-skills-room-b-proof.mjs';""")
source=replace_once(source,"  const packet=await rpc('native_checkout_profile',{p_public_course_id:publicCourse,p_context:context});","  const blsSkills=publicCourse==='210549'&&context==='bls-skills';\n  if (context==='bls-skills'&&!blsSkills) throw Error('invalid_context');\n  if (blsSkills&&(!deps.blsSkillsEnabled?.()||selection.session)) throw Error('native_registration_unavailable');\n  const packet=await rpc('native_checkout_profile',{p_public_course_id:publicCourse,p_context:context});")
source=replace_once(source,r"""   const page=CONTEXTS[context];if(!page||session)throw Error('invalid_context');
   const all=skillsOffers(await deps.publication(page),context,now(),publicCourse);
   const matches=all.filter(o=>selection.selectionId?o.selectionId===selection.selectionId:
    o.localStart===`${selection.date}T${selection.startTime}`&&(!selection.instructor||o.instructor===selection.instructor)&&(!selection.location||o.location===selection.location));
   if(matches.length!==1)throw Error('session_not_available');offer=matches[0];
    await rpc('native_checkout_release_abandoned',{p_starts_at:offer.startsAt,p_ends_at:offer.consumptionEndsAt});""","   if(blsSkills){\n    const s=blsSkillsSelection(selection);\n    if(!s || view.baseCents!==5500 || view.profileKey!=='native_bls_skills_only' ||\n       packet.physicalCourseId!=='509474' || view.maxStudents!==2 ||\n       !view.fields.some(f=>f.wire==='onlineCompleted'&&f.required===true) ||\n       view.defaultChoices.length!==1 || view.defaultChoices[0]!=='skills_only')\n      throw Error('invalid_checkout_profile');\n    const instant=easternInstant(s.date+'T'+s.startTime);\n    if(!instant || Date.parse(instant)<=now()) throw Error('session_not_available');\n    offer=await rpc('bls_skills_seated_offer',{p_start:instant});\n    if(!offer){\n     offer=blsSkillsProof(await deps.publication('bls'),s,now(),{enabled:true,scope:'brian-shipyard-b.v1'});\n     if(offer)offer.checkoutProof='bls-skills-room-b.v1';\n    }\n    if(!offer || (selection.selectionId&&offer.selectionId!==selection.selectionId))\n       throw Error('session_not_available');\n   }else{\n    const page=CONTEXTS[context];if(!page||session)throw Error('invalid_context');\n    const all=skillsOffers(await deps.publication(page),context,now(),publicCourse);\n    const matches=all.filter(o=>selection.selectionId?o.selectionId===selection.selectionId:\n     o.localStart===`${selection.date}T${selection.startTime}`&&(!selection.instructor||o.instructor===selection.instructor)&&(!selection.location||o.location===selection.location));\n    if(matches.length!==1)throw Error('session_not_available');offer=matches[0];\n    await rpc('native_checkout_release_abandoned',{p_starts_at:offer.startsAt,p_ends_at:offer.consumptionEndsAt});\n   }")
source=replace_once(source,"   expected+=selected.amountCents;wire.push(w);inputs.push","   if(m.context==='bls-skills'&&(w.onlineCompleted!==true || selected.amountCents!==5500 ||\n      selected.addons.length!==0 || selected.selectedChoices.length!==1 || selected.selectedChoices[0]!=='skills_only'))\n     throw Error('invalid_course_option');\n"+"   expected+=selected.amountCents;wire.push(w);inputs.push")
old_index=index.read_text()
new_index=replace_once(old_index,'},enabled:()=>Deno.env.get("SKILLS_SESSION_RESERVATIONS_ENABLED")!=="false",','},enabled:()=>Deno.env.get("SKILLS_SESSION_RESERVATIONS_ENABLED")!=="false",blsSkillsEnabled:()=>Deno.env.get("BLS_SKILLS_ONLY_CHECKOUT_ENABLED")==="true",')
if helper.exists():
    raise RuntimeError("helper already present; apply to pristine v25")
helper.write_text((ROOT / "../helpers/bls-skills-room-b-proof.mjs").resolve().read_text())
generic.write_text(source)
index.write_text(new_index)

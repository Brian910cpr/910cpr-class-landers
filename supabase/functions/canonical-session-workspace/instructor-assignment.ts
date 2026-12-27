/** Canonical assignment projection; never infer identity from a workspace mirror. */
export const INSTRUCTOR_SELECT = [
  "lead_instructor_id",
  "canonical_lead:people!class_sessions_lead_instructor_id_fkey(id,display_name,active)",
  "instructor_roles:class_session_instructors!class_session_instructors_class_session_id_fkey(role,instructor_id,person:people!class_session_instructors_instructor_id_fkey(id,display_name,active))",
].join(",");

export function instructorAssignment(row: any) {
  const name = (person: any) => typeof person?.display_name === "string" ? person.display_name.trim() : "";
  const roles = row?.instructor_roles;
  const leadId = row?.lead_instructor_id;
  const lead = row?.canonical_lead;
  const validLead = Boolean(leadId && lead?.id === leadId && name(lead));
  const assistants = new Map<string, {name:string; active:boolean}>();
  let conflicting = false;
  let unknownAssistant = false;
  let leadCorroborated = false;
  for (const role of Array.isArray(roles) ? roles : []) {
    if (role?.role === "lead") {
      if (!role.instructor_id || role.instructor_id !== leadId) conflicting = true;
      else leadCorroborated = true;
    } else if (role?.role === "assistant") {
      if (role.instructor_id && role.instructor_id === leadId) {
        conflicting = true;
      } else if (!role.instructor_id || role.person?.id !== role.instructor_id || !name(role.person)) {
        unknownAssistant = true;
      } else {
        assistants.set(role.instructor_id, {name:name(role.person),active:role.person.active === true});
      }
    }
  }
  const state = !Array.isArray(roles) ? "assignment_unavailable" :
    conflicting ? "assignment_conflict" :
    !validLead ? "unassigned" : lead.active !== true ? "inactive_lead_review" : "assigned";
  return {
    state,
    lead_name: validLead ? name(lead) : null,
    lead_corroborated: leadCorroborated,
    assistants: [...assistants.values()].sort((a,b) => a.name.localeCompare(b.name)),
    assistants_state: !Array.isArray(roles) || unknownAssistant ? "unverified" : "verified",
  };
}

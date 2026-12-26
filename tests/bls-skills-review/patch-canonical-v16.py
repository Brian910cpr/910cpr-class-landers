#!/usr/bin/env python3
"""Apply only the BLS Skills helper to a downloaded hosted canonical-demand v16 snapshot."""
from pathlib import Path
import sys
path = Path(sys.argv[1]) / "canonical-scheduling-demand/index.ts"
source = path.read_text()
function = "export async function handleRequest(req: Request) {"
sessions = "      sessions: await loadDemand(range.start, range.stop),"
if source.count(function) != 1 or source.count(sessions) != 1 or "loadBlsSkillsSeatedOffers" in source:
    raise SystemExit("Unexpected canonical-demand revision; refusing patch")
source = source.replace(function, "// Reuse the owner-authenticated canonical demand read for the existing refresh.\nasync function loadBlsSkillsSeatedOffers() {\n  if (Deno.env.get(\"BLS_SKILLS_ONLY_CHECKOUT_ENABLED\") !== \"true\") return [];\n  const {url,key}=serviceConfig();\n  try {\n    const result=await fetch(`${url}/rest/v1/rpc/list_bls_skills_seated_offers`,{\n      method:\"POST\",headers:{apikey:key,authorization:`Bearer ${key}`,\"content-type\":\"application/json\"},\n      body:\"{}\",signal:AbortSignal.timeout(5000),redirect:\"error\",\n    });\n    const body=await result.json();\n    return result.ok && Array.isArray(body) ? body : [];\n  } catch { return []; }\n}\n\n" + function)
source = source.replace(sessions, sessions + "\n      ...(Deno.env.get(\"BLS_SKILLS_ONLY_CHECKOUT_ENABLED\") === \"true\" ?\n        {bls_skills_seated_offers: await loadBlsSkillsSeatedOffers()} : {}),\n")
path.write_text(source)

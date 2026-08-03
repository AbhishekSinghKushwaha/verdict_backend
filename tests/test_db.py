from app.ingestion.embedder import embed_query
from app.db.supabase import get_supabase

ORG_ID = "b6755797-c1a1-4ece-bc12-32217caa5192"
sb = get_supabase()
res = sb.table("organizations").select("id, name, slug").limit(5).execute()
print("Connected. Rows in organizations:", len(res.data))
print(res.data)

vec = embed_query("when does this contract auto renew?")
res = sb.rpc("search_clauses_vector", {
    "query_embedding": vec, "p_org_id": ORG_ID, "match_count": 5
}).execute()
print(res)
for r in res.data:
    print(round(r["score"], 3), r["clause_type"], r["text"][:80])
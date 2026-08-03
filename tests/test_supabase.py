from supabase import create_client
import os
from dotenv import load_dotenv

load_dotenv()

sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SECRET_KEY"])

res = sb.table("organizations").select("id, name, slug").limit(5).execute()
print("Connected. Rows in organizations:", len(res.data))
print(res.data)

# pgvector check
sb.rpc("search_clauses_vector", {
    "query_embedding": [0.0] * 384,
    "p_org_id": "b6755797-c1a1-4ece-bc12-32217caa5192",
    "match_count": 1,
}).execute()
print("pgvector RPC reachable")

# seed an org so later phases have a tenant to work with
org = sb.table("organizations").insert({"name": "Test Org", "slug": "test-org"}).execute()
print("Seeded org id:", org.data[0]["id"])
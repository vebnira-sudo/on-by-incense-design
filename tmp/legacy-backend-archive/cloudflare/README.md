# Parked Cloudflare implementation

This folder contains the earlier Worker/D1/R2 option. It is **not used by the current Python JSON backend** and should not be deployed for the new setup. It is kept temporarily as a rollback/reference until the Python server, data migration, uploads, and tests have been verified. After verification, the owner can remove this folder and the matching `cloudflare/` asset-ignore entry.

The live Supabase project is also left untouched while its existing products, settings, orders, enquiries, and photos are exported and imported. The Python migration procedure is in [`../migration/README.md`](../migration/README.md).

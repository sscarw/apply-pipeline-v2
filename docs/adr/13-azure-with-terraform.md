# Azure, described in Terraform

**Enacted:** 2026-12-06

**Area:** `infra`

| Decision | Reason |
| --- | --- |
| The service is hosted on Azure, and every Azure resource is created from Terraform; dev and production come from the same code. | The owner wants hands-on Azure and Terraform experience. Infrastructure in code can be reviewed, repeated and rebuilt, instead of living in clicks in a portal. |
| Terraform state lives in Azure Storage, never in git; secrets are kept out of the state where possible. | State holds resource details and sometimes secrets, and must be shared and locked between runs. |

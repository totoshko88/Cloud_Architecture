# Static IaC ingest (`rule-engine-ingest`)

`rule-engine-ingest` turns an infrastructure-as-code template into the existing inventory Snapshot, so `rule-engine-draw` can draw it without any change. It reads **CloudFormation** (YAML or JSON), **Terraform JSON** (a plan from `terraform show -json` or a state file, see [Terraform JSON](#terraform-json)), **Terraform HCL** (`.tf` files, see [Terraform HCL](#terraform-hcl)) and Bicep as the ARM JSON `bicep build` writes (see [ARM JSON (Bicep)](#arm-json-bicep)). AWS SAM templates are read as CloudFormation (see [SAM](#sam)). VPC and subnet containers are opt-in (`--topology`, below).

## Use

```bash
rule-engine-ingest --from cloudformation --input stack.yaml --out out/ \
    --boundary-id my-stack --region eu-west-1
rule-engine-check-snapshot --snapshot out/inventory-aws-my-stack-eu-west-1-2026-01-01_0000
rule-engine-draw --snapshot out/inventory-aws-my-stack-eu-west-1-2026-01-01_0000 \
    --provider aws --type landscape --relationships out/relationships.json --out out/diagram
```

For a `landscape`, `rule-engine-draw` also writes the paired flow summary next to it: `out/diagram-summary.drawio` and `out/diagram-summary.diagram.md` (the landscape's `summary_of` names it, and it names the landscape as its `detailed_view`). When `--out` contains `landscape` that word becomes `summary` instead. A Snapshot of 12 resources or fewer draws one node per resource. A larger one is grouped, one node per role (else per lane and scope, else per lane) labelled with its count and first members, so every resource is represented. Pass `--no-summary` to write the landscape alone (its `summary_of` then points at a file that is not there, a `summary-of-unresolved` WARNING).

| Option | Meaning |
| --- | --- |
| `--input FILE` | Template file, repeatable. Regular files only; symbolic links and missing files are refused. With `--from terraform` a directory (or a `.tf` / `.tf.json` file) is read as Terraform configuration. |
| `--out DIR` | Receives `inventory-aws-<boundary>-<region>-<stamp>/` and `relationships.json`. Nothing is overwritten. |
| `--boundary-id`, `--region` | Folder-name segments and manifest values (the `--from` value and `unspecified` by default). Letters, digits, `_ . -`. |
| `--stamp YYYY-MM-DD_HHMM` | Folder stamp. Default is the fixed `2026-01-01_0000`, never the clock, so output is reproducible. |
| `--strict-types` | Exit 2 when any resource type is unmapped. |
| `--topology` | Also write `topology.json` (VPC and subnet containers and which node sits in which) when the template declares a VPC. Off by default. |
| `--aggregate`, `--aggregate-min N` | Collapse same-type resources with the same neighbours into one counted node (see [Large inputs](#large-inputs)). Off by default; groups of `N` or more (default 3, at least 2). |
| `--split auto\|vpc\|module` | Write one Snapshot per VPC or Terraform module plus a summary and an index (see [Large inputs](#large-inputs)). Off by default. |
| `--max-bytes`, `--max-resources` | Input budgets (10 MiB, 5000). |

Exit codes: `0` written, `2` usage error, unsafe or over-budget input, or `--strict-types` with an unmapped type. A summary goes to stderr; the paths of the Snapshot and of `relationships.json` go to stdout.

## What is written

- Domain files such as `compute.json` and `storage.json` (`{"service": ..., "resources": [...]}`) and one `resources/<domain>-<id>/resource.json` per drawn resource, in the Normalized Resource shape. `id` and `name` are the template's logical id. `resource_type` comes from `mappings/iac-types.yaml`.
- `00-MANIFEST.md` with the seven mandatory fields and an exact `file_count`.
- `failures.json`: `failures` lists every resource that is **not drawn** with its reason (`unmapped`, `ignored`, `plumbing`, `container`, `opaque-nested-stack`); `notes` lists template-level findings (`conditional`, `unresolved-reference`, `unknown-tag`, `transform-not-expanded`). Every template resource is either drawn or in `failures`, never both and never neither. The Snapshot gate and `rule-engine-reconcile` skip this file.
- `relationships.json` next to the Snapshot folder (not inside it, because the Snapshot gate counts list items in every root JSON file): a list of `{source, target, label, kind}`. `rule-engine-draw` reads `source`, `target` and `label`.

## Type table

`mappings/iac-types.yaml` has one row per native type, with exactly one of `role` (drawn, plus the `domain` file it lands in), `container`, `plumbing`, `ignore` or `opaque`. It holds CloudFormation and SAM (`AWS::...`), Terraform (`aws_...`) and Azure ARM spellings, read by `--from cloudformation`, `--from terraform` and `--from bicep`. A `role` is one of the 16 core roles or one of the five extended draw roles below. A type that is not listed is reported as `unmapped`. It is never drawn as a look-alike icon and never dropped silently. Where `profiles/terminology.yaml` also resolves a type, a test checks that both give the same role. To add a type, add a row; no code changes.

## Edges

A reference becomes an edge only between two **drawn** resources.

- Direct reference (`Ref`, `Fn::GetAtt`, `Fn::Sub`): the referencing resource is the source (`kind: reference`, label `uses`).
- Through **plumbing** (listener, target group, record set, event-source mapping): the plumbing is not a node. The drawn resources it connects are joined from the earlier lane to the later one, and not at all inside one lane (`kind: via-plumbing`, label `routes to`).
- Identity, control and container resources (`ignore`, `container`) never carry an edge. `DependsOn` is ordering and is not an edge. One edge per pair of resources.

Edges carry a text label on purpose. `rule-engine-draw` turns a missing label into a numbered marker but writes no Flow list for it, and a numbered marker without a Flow list is a `flow-legend` ERROR.

## Extended draw roles

Five roles sit beside the 16 core roles (`constants.EXTENDED_RESOURCE_TYPES`; `constants.DRAW_ROLES` is both). They are the names that already existed as icon keys in `mappings/roles.yaml` and the provider mappings, so no icon mechanism is new. The core stays the contract of the terminology table and of collectors; `schemas/inventory.schema.json` lists all 21 so a Snapshot written by ingest validates.

| Role | Lane | Scope | AWS | Azure |
| --- | --- | --- | --- | --- |
| `dynamodb` | data | regional (default) | DynamoDB table | Cosmos DB account (`azure2/databases/Azure_Cosmos_DB.svg`) |
| `sns` | async | regional | SNS topic | Event Grid topic, domain, system topic (`azure2/integration/Event_Grid_Topics.svg`) |
| `api_gateway` | router | regional | API Gateway REST and HTTP API | API Management service (`azure2/app_services/API_Management_Services.svg`) |
| `ecs` | workers | regional | ECS cluster and service | Container Apps, Container Instances (`azure2/containers/Container_Instances.svg`) |
| `step_functions` | workers | regional | Step Functions state machine, `AWS::Serverless::StateMachine` | none (no ARM type maps) |

- **Why these.** The 40-type lists left DynamoDB, SNS, API Gateway and three ECS types unmapped on Terraform, and Cosmos DB, API Management and Container Apps on Azure; they are the commonest services of a serverless or container stack. `step_functions` is the only role added for SAM (`AWS::Serverless::StateMachine`).
- **Placement.** All five are regional services: with `--topology` they stay in the region box beside the VPC, never forced into a subnet. ECS is a regional control plane (its tasks' network interfaces are not drawn). They are not listed in `layout.base.ROLE_SCOPE` (listing them would make `layout()` reject a hand-written spec that puts one in a VPC, for example next to a gateway endpoint), and `--topology` treats an unlisted role as regional, so ingest output keeps them in the region box. `scope-placement` does not judge them.
- **Plumbing, not nodes.** An ECS task definition, the API Gateway resource / method / integration / deployment / stage rows and their v2 route / integration / stage rows are plumbing, so the API is joined to the function behind it (`routes to`) and the service to the queue or table its task points at.
- **Icons.** Azure uses built-in draw.io `azure2` shapes, so those need no icon pack. AWS uses the provider mapping's existing entries (official AWS pack SVG paths, as every AWS role does); the fast CI jobs draw them without the pack, and the pack is only needed for the raster. GCP and OCI have an icon for `dynamodb` and `api_gateway` only, so drawing an `sns`, `ecs` or `step_functions` Snapshot with `--provider gcp|oci` stops with the usual `no icon for role` error. Ingest only writes AWS and Azure Snapshots.
- **Domains.** `database` (`dynamodb`), `messaging` (`sns`), `containers` (`ecs`), `serverless` (`api_gateway`, `step_functions`; inventory-standards.md has no domain for an API front door, and the functions behind it are in the same file).

## SAM

`--from cloudformation` accepts a template with `Transform: AWS::Serverless-2016-10-31` (a string or a list that contains it). Nothing is expanded or executed and no `sam` binary or network is used; the template text is the only input.

- **Types.** `AWS::Serverless::Function` is `serverless_fn`, `Api` and `HttpApi` are `api_gateway`, `SimpleTable` is `dynamodb`, `StateMachine` is `step_functions`. `LayerVersion` is `ignore` (a code layer is not a node). `Application` is `opaque`: a nested application is reported and never fetched.
- **Event edges.** In a function's `Events`, an `Api`, `HttpApi`, `SQS`, `SNS`, `S3`, `DynamoDB` or `Kinesis` event whose properties hold a literal `Ref`, `Fn::GetAtt` or `Fn::Sub` of a resource of the template gives an edge **from that resource to the function** (`kind: event`, label `triggers`). A resource that is an event source has no second `uses` edge in the other direction. `Schedule`, `CloudWatchEvent` and `EventBridgeRule` name no resource, so they give no edge. An `Api` or `HttpApi` event without a literal `RestApiId` / `ApiId` leaves the implicit API (`ServerlessRestApi`) that SAM would create; it is not drawn and the function gets an `implicit-api` note with a fixed phrase.
- **Policies and environment.** Policy templates (`DynamoDBCrudPolicy`, `SQSSendMessagePolicy`, `S3ReadPolicy` ...), inline policy statements, `Environment.Variables`, `DeadLetterQueue` and `DefinitionSubstitutions` are read like any property: a literal reference to a drawn resource is a `uses` edge from the function (or state machine). Execution roles and permissions SAM would generate are not synthesised.
- **Globals.** Only references in `Globals` are read, and only for the type they name (`Globals.Function` for every function, `Api`, `HttpApi`, `SimpleTable`, `StateMachine`). They add `uses` edges; they never change a role. Their values are not part of a resource's digest.
- **Notes.** The template gets one `transform-not-expanded` note (for SAM: its implicit resources are not created; for another transform: not applied). An event source that is not a resource of the template is an `unresolved-reference` note, as for any reference.
- **Limits.** A `!If` or `Fn::Sub` that hides which resource is the source is not followed. Implicit resources (the `ServerlessRestApi`, `ServerlessHttpApi`, execution roles, permissions) are never created. A Kinesis stream or an event bus is not drawn yet because it has no role.

## Safety

The parser reads bytes and builds data. It does not fetch, run or evaluate anything.

- YAML goes through a `SafeLoader` subclass. Short-form tags (`!Ref`, `!GetAtt`, `!Sub`, ...) are mapped to their long form; an unknown tag is kept and reported. `!!python/...` tags are refused.
- Budgets are checked before the document is built: file size, nesting depth (50) and the number of nodes **counting every visit of an aliased node** (200000), which stops alias bombs and recursive aliases. Duplicate keys, multiple YAML documents and a repeated logical id across files are refused.
- No template value is copied into the Snapshot. A resource keeps its logical id, its type, literal `Tags` (redacted) and a SHA-256 digest of its properties computed with secret-named keys dropped. Parameter defaults, including `NoEcho` ones, are never read.
- Before anything is written, every file is checked with the shared secret detector; a hit aborts with exit 2 and nothing is written.
- `tests/test_iac_security_guards.py` scans the package source: no `subprocess`, `socket`, `urllib`, `os`, `eval`, `exec`, `yaml.load`, and only the input reader and the type table open files.

## Topology (opt-in)

```bash
rule-engine-ingest --from cloudformation --input stack.yaml --out out/ --topology
rule-engine-draw --snapshot out/inventory-aws-... --provider aws --type landscape \
    --relationships out/relationships.json --topology out/topology.json --out out/diagram
```

`topology.json` is `{containers: [{id, kind: vpc|subnet, parent, label}], members: [{node, container}]}`. A subnet's parent is the VPC it references (a subnet with none is left out). A drawn resource is a member of the first subnet (by logical id) it references, directly or through one undrawn resource such as a DB subnet group; failing that, of the first VPC it references. `rule-engine-draw --topology` then draws account, region, VPC and subnet boxes (types `simple`, `summary`, `landscape`, `dataflow`; refused for `context`, `c4-container`, `access`):

- network-scoped roles (compute, managed SQL, load balancer, cache, file system) sit in their subnet;
- regional roles (object store, queue, Lambda, secrets) sit in the region box, in a row under the VPC, as the service scope table requires, even when they reference a subnet;
- global roles (CDN, DNS, WAF) form the edge band above the region.

Without `--topology` on either command the output is the flat account box and byte-identical to before.

## Terraform JSON

```bash
terraform plan -out plan.bin && terraform show -json plan.bin > plan.json   # run by you, outside the engine
rule-engine-ingest --from terraform --input plan.json --out out/ --region eu-west-1 --topology
rule-engine-ingest --from terraform --input terraform.tfstate --out out-state/
```

`rule-engine-ingest` never runs terraform: no `init`, no provider, no module download, no network. It reads JSON you produced and detects the shape by its keys:

| Document | Detected by | Resources from | Edges from |
| --- | --- | --- | --- |
| plan (`terraform show -json plan.bin`) | `planned_values`, `resource_changes` or `configuration` | `planned_values.root_module` and every `child_modules` entry; a `resource_changes` entry missing there (no `deposed`) | `configuration` expression `references` and link attributes |
| shown state (`terraform show -json`) | `format_version` and `values` | `values.root_module` and its child modules | link attributes |
| state file (`terraform.tfstate`) | `version` (only 4) and `resources` | `resources[].instances[]` | instance `dependencies` and link attributes |

A `.tf.json` configuration file (top-level `resource`) is not plan JSON: name it `*.tf.json` or pass a directory and it is read as [Terraform HCL](#terraform-hcl).

- **Ids.** A node's id is the full Terraform address with the module path and the `count` / `for_each` index as Terraform writes it: `module.app[0].aws_instance.web["blue"]`. The Snapshot `id` and `name` keep it verbatim; the node id is its slug (`module-app-0-aws-instance-web-blue`). Two addresses that slug to one id (`web["a.b"]` and `web["a-b"]`) are refused with exit 2, never silently merged. The same address in two input files is refused.
- **References.** A configuration reference is resolved inside its own module instance, so `module.svc[0]` and `module.svc[1]` stay apart. An indexed reference (`aws_subnet.private[1]`) names that one instance; a bare one (`aws_subnet.private`, which is what `count.index` gives) names every instance. Inputs, locals, `each` / `count` values and data sources are not resources. A reference to a module output (`module.db.endpoint`) is not followed and is noted in `failures.json` as `unresolved-reference`, so edges across a module boundary are missing.
- **Link attributes.** In a state (and a plan where values are known) `vpc_id`, `subnet_id`, `subnet_ids`, `subnets`, `security_groups`, `vpc_security_group_ids`, `target_group_arn`, `load_balancer_arn`, `target_id`, `db_subnet_group_name`, `function_name`, `event_source_arn`, `domain_name` and a few more are matched against other resources' `id`, `arn`, `dns_name` and bucket domain names. A value carried by two resources is ambiguous and not used.
- **Edges** then follow the same rules as for CloudFormation (direct reference `uses`, through plumbing `routes to`). State `dependencies` also contain pure ordering (`depends_on`), which this reading cannot tell apart.
- **Topology.** `--topology` works as above: `aws_vpc` / `aws_subnet` are the containers, a subnet's parent is the VPC it references, a resource's home is the subnet it references (directly, or through one undrawn resource such as `aws_db_subnet_group`).
- **Notes, not resources.** Data sources (`mode: data`) are notes (`data-source`); a resource the plan only deletes is a note (`planned-delete`). Every managed instance is drawn or in `failures`, exactly once.
- **Secrets.** Only the address, type, `tags` and a digest are kept. The digest drops every attribute Terraform marks sensitive (`sensitive_values`, `sensitive_attributes`) and every secret-named key. Tags with a secret-named key are redacted, and a tag whose value is secret-shaped (an inline `password=`, a JWT) is dropped. Plan `variables`, `prior_state`, outputs and every other attribute value are never read into the output; the shared secret detector runs on every file before anything is written. Remote state is not fetched and `*.tfvars` is not read.
- **Types.** Terraform `aws_*` rows map to the same roles as CloudFormation; other providers' types (`random_password`, `null_resource`) and AWS types without a role are `unmapped`. Of a curated list of 40 common Terraform AWS types (`tests/test_iac_terraform_json.py`; general knowledge, not a corpus), 21 are drawn and all 40 have a row (before the extended roles: 16 drawn, 34 with a row). The 5 new drawn types are DynamoDB table, SNS topic, API Gateway REST API, ECS cluster and ECS service; the ECS task definition is plumbing.

## Terraform HCL

```bash
pip install 'rule-engine[iac-hcl]'          # once: the optional HCL parser
rule-engine-ingest --from terraform --input infra/ --out out/ --region eu-west-1 --topology
rule-engine-ingest --from terraform --input network.tf --input app.tf --out out/
```

`--input` may be a directory (its own `*.tf` and `*.tf.json` files, sorted by name, **not** its subdirectories), or `.tf` / `.tf.json` files. All inputs are one root module. Plan or state JSON and HCL cannot be mixed in one run (exit 2).

- **Optional dependency.** `.tf` text is parsed by [`python-hcl2`](https://github.com/amplify-education/python-hcl2) (MIT licence; pulls `lark` and `regex`), declared as the extra `iac-hcl` (`python-hcl2>=8.2,<9`; the output format of 8.x is what the reader expects) and imported only when a `.tf` file is read. Without it the command exits 2 with `reading Terraform .tf files needs the optional package python-hcl2; install it with pip install 'rule-engine[iac-hcl]'`, no traceback. The base install has no new dependency; CloudFormation, plan / state JSON and `*.tf.json` never need the extra. The `dev` extra includes it so the tests (and CI) run the HCL cases.
- **Static only.** No `terraform init` / `plan` / `validate`, no provider, no network, no module download, no function evaluation.
- **Addresses and instances** follow the JSON reader: `aws_instance.web`, `aws_subnet.private[1]`, `aws_sqs_queue.q["orders"]`. `count` is expanded only when it is an integer literal (`count = 0` draws nothing and is noted as `count-zero`); `for_each` only when it is an object literal whose keys have no interpolation. Anything else (`count = var.n`, `for_each = toset([...])`, `for_each = local.map`) is **one node at the bare address** plus a note (`count-unexpanded`, `for-each-unexpanded`); no expression is evaluated.
- **Edges** come from references in attribute expressions (also inside `dynamic` blocks and string interpolations), resolved by the same code as the plan JSON reader: an indexed reference with a literal index (`aws_subnet.s[0]`, `q["orders"]`) names that instance, every other form (`aws_subnet.s`, `aws_subnet.s[*]`, `aws_subnet.s[count.index]`) names all instances. `var.`, `local.`, `each.`, `count.`, `data.` and iteration names are not resources. A reference to a module output is a note (`unresolved-reference`), as is one to a resource not declared in the input. `depends_on`, `count` / `for_each` expressions, `lifecycle`, `provisioner` and `connection` give no edge, which is also what a plan's `configuration` expressions give. There is no link-attribute matching (a configuration has no ids).
- **Modules.** A `module` block is a note (`module-not-expanded`); its source is never read, fetched or echoed, and its resources are not drawn. Resources inside a local module directory are read only if you pass that directory as an input (as its own root, so its addresses have no module prefix).
- **Topology and unmapped types** behave as for JSON: `aws_vpc` / `aws_subnet` are the containers, unmapped types go to `failures.json`, no role is added.
- **Secrets.** `variable` blocks (defaults included), `locals`, `output`, `provider`, `terraform` and `data` bodies are never put in the output, and `*.tfvars` files and `.terraform/` are never opened (naming a `.tfvars` file is an error). Only the address, type, redacted literal `tags` and a digest of the attributes (secret-named keys dropped) are kept; a tag with an interpolation is dropped, a secret-shaped tag value is dropped. A parse error names the file and line, never the source text. The shared secret detector still runs on everything before it is written.
- **`*.tf.json`** is plain JSON read with the same depth and node budgets; it needs no extra.

### HCL versus plan JSON of the same stack

`tests/fixtures/iac/terraform-hcl/web-tier/` is the stack of `tests/fixtures/iac/terraform/tf-1-plan-web-tier.json` written as HCL. Both give the same 9 drawn nodes, the same 6 edges, the same topology and the same `failures` list. They differ in the notes (a plan knows its `planned-delete`; the HCL has the `module-not-expanded` call) and in the digests (a plan holds computed values, a configuration holds expressions), so a digest is only comparable between two runs of the same format. What HCL cannot know: computed ids and ARNs, the real number of instances behind `count = var.n` or `for_each = local.x`, anything a module creates, and which `count` expression is true.

## Large inputs

`rule-engine-draw --type landscape` refuses a Snapshot of more than 50 role-bearing resources (`SnapshotSplitRequired`). Two opt-in flags of `rule-engine-ingest` bring a large template or plan under that cap. Without them nothing changes: the output and every golden are byte-identical.

```bash
rule-engine-ingest --from terraform --input plan.json --out out/ --aggregate
rule-engine-ingest --from terraform --input plan.json --out out/ --aggregate --split auto --topology
```

**`--aggregate`.** Resources are grouped by one deterministic key: the native type plus the resources they reference, the resources that feed them (SAM events) and the resources that reference them. Subnet and VPC references are part of that, so members of a group share a container. A group of 3 or more (`--aggregate-min`) becomes one node whose id is its label: `aws_instance.web[0..11] x12` when the members are one indexed resource, else `<first member> x<N>` (members in natural order, so `[2]` sorts before `[10]`). The node keeps the members' common tags and carries a digest of their digests; edges, the topology and `relationships.json` see only the aggregate. Every member stays on record: `failures.json` has one note per member, reason `aggregated`, detail `member of <aggregate id>`, and the stderr summary lists each aggregate. Limit: one pass, so members whose neighbours are themselves aggregated are not merged (their raw neighbour ids differ); two groups with the same type but different neighbours stay two nodes.

**`--split`.** With `auto` nothing happens unless the drawn count (after `--aggregate`) is over the landscape cap of 50; `vpc` and `module` always split when they find two groups. `auto` tries `vpc` first (the same VPC and subnet reading as `--topology`), then `module` (Terraform addresses, the first `module.<name>` segment, `root` for the rest). A resource that is not in a VPC (a bucket, a queue) joins the group of its nearest neighbour that is; one with no such neighbour goes to `shared`. Every resource, drawn or not, lands in exactly one part, so nothing is dropped. Layout under `--out`:

```text
parts/<group>/inventory-<provider>-<boundary>-<group>-<region>-<stamp>/   one Snapshot per group
parts/<group>/relationships.json, topology.json                           edges inside the group
summary/inventory-<provider>-<boundary>-summary-<region>-<stamp>/         one node per (group, type), counted
summary/relationships.json                                                edges between those nodes
split-index.json                                                          mode, cap, parts, summary, edges that cross groups
```

Folder names are the group id lower-cased with `[^a-z0-9]` turned into `-`; two groups that collapse to the same name are an error. Draw each part as a `landscape` and the summary as a `summary` or `landscape`:

```bash
rule-engine-draw --snapshot out/parts/vpc0/inventory-... --provider aws --type landscape \
    --relationships out/parts/vpc0/relationships.json --out out/diagram-vpc0
```

Limits: an edge between two groups is not drawn in either part, only in the summary and in `split-index.json` (`cross_edges`); a part or the summary can still be over 50 nodes, which is reported on stderr (add `--aggregate`); the summary holds one node per group and type, so many groups of many types can exceed the cap; `--split` does not write the top-level `relationships.json` or `topology.json`, and refuses to overwrite `parts/`, `summary/` or `split-index.json`. `--strict-types` applies to the parts.

## Known limits

- **Topology is a reading of references.** A resource that references several subnets (a load balancer) is nested in the first one only. A network-scoped resource that references no subnet, or only a VPC that has subnets (the layout engine overlaps a VPC-direct node with subnet nodes), goes in the region box; `rule-engine-draw` prints a `scope-placement` layout warning and `rule-engine-lint` reports it as an ERROR on a landscape, so the gap is visible instead of guessed. Availability-zone boxes, security groups, route tables and public/private subnet styling are not drawn. Container captions use the logical id, not the CIDR. A template with no VPC gets no `topology.json`.
- **Types without a role** (NAT/IGW, Kinesis, EventBridge, IAM and others) are reported, not drawn. DynamoDB, SNS, API Gateway, ECS and Step Functions have a role since 1.19.0 (see [Extended draw roles](#extended-draw-roles)).
- **More than 50 drawn resources**: `rule-engine-draw --type landscape` refuses with a split request. Collapsing replicas and splitting by VPC is not implemented.
- `Condition` resources are drawn as normal and noted; there is no overlay for "may not exist" yet. `Transform` other than SAM is not expanded; SAM is read statically (see [SAM](#sam)). Nested stacks are not fetched, `Fn::ForEach` and `Fn::Transform` are not expanded.
- Unconnected nodes are common (a bucket nothing references) and give `node-connectivity` / `graph-islands` WARNINGs. They are not hidden or linked by invented edges.
- The raster export of `rule-engine-draw` needs the draw.io CLI and the icon packs and is skipped when they are absent; the `.drawio` and `.diagram.md` are still written.
- Reference-derived edges are a reading of the template, not a statement about runtime traffic.

## ARM JSON (Bicep)

```bash
bicep build main.bicep --outfile main.json        # run by you, outside the engine
rule-engine-ingest --from bicep --input main.json --out out/ --boundary-id my-rg --region westeurope --topology
rule-engine-draw --snapshot out/inventory-azure-my-rg-westeurope-2026-01-01_0000 --provider azure \
    --type landscape --relationships out/relationships.json --out out/diagram
```

`--from arm` is an alias. The input is the compiled ARM template, in either shape `bicep build` writes: symbolic names (`languageVersion` 2.0, `resources` is an object) or the classic array with nested child `resources`. A `.bicep` file is refused with the `bicep build` command to run; no `bicep` binary is called, no module is restored and nothing is fetched. The Snapshot is `inventory-azure-...` (`--provider` is `azure` for this source and refused otherwise). Resource group and subscription are not read: `--boundary-id` names the boundary.

- **Static only.** `json.loads` within the usual size, depth and node budgets. Template functions are not evaluated. Edges come from `dependsOn`, the `parent` property, `resourceId('Type', 'name', ...)` calls whose arguments are all string literals, and `reference` / `resourceInfo` / `list*` calls whose first argument is a literal symbolic name. A child name written as `[format('{0}/{1}', 'a', 'b')]` or `[concat('a', 'b')]` over literals only is substituted (this is how `bicep build` names a child); any other function, `parameters()` or `variables()` is not. Whatever stays unknown is an `unresolved-reference` note with a fixed phrase, never the template text.
- **Ids.** The symbolic name, else `<type without namespace>/<name>` (`virtualNetworks/vnet-main`); a name that is an expression becomes `expr1`, `expr2` ... in document order. Nested children append `/<child type>/<name>`; a repeated id gets `#2` and a `duplicate-id` note. Matching of type names is case-insensitive.
- **Nested deployments.** `Microsoft.Resources/deployments` with an inline `template` is expanded (ids prefixed with the deployment id, a `nested-deployment` note); its parameter values are not followed, so there is no edge between a module's resources and the outer ones. A `templateLink` deployment is `opaque` (a `linked-template` note) and never fetched.
- **Copy loops and conditions.** One node stands for a whole `copy` block (`copy-loop` note, not expanded). `condition` gives a `conditional` note. `existing: true` resources are not drawn (`existing-resource` note).
- **Subnets.** Subnets declared inline in a virtual network's `properties.subnets` (literal names) become subnet containers, as separate `.../subnets` resources do. `--topology` places a node in the subnet it references directly or through one undrawn resource (a network interface).
- **Secrets.** Parameters are never read, so a `secureString` / `secureObject` default cannot reach any output. Properties are only hashed, after secret-named keys (`*password`, `*secret`, `*key`, `connectionString`, `sas*`) and values that use a secure parameter are dropped. `Microsoft.KeyVault/vaults/secrets` is `ignore`. `tests/test_iac_bicep_arm.py` plants canaries in every such place and asserts none reaches an output file.
- **Types.** The `azure:` table in `mappings/iac-types.yaml` uses the 16 core roles and the extended ones. A `:kind` suffix refines a type by the resource's `kind`: `Microsoft.Web/sites:functionapp` is a serverless function, `Microsoft.CognitiveServices/accounts:openai` / `:aiservices` an LLM platform; plain web apps, Event Hubs, Container Registry and similar are `unmapped` in `failures.json`, never a look-alike. Cosmos DB is `dynamodb`, API Management `api_gateway`, Container Apps and Container Instances `ecs`, Event Grid topics and domains `sns` (see below). Application Gateway is mapped to the `lb` role.

Of a curated list of 40 common Azure ARM types (general knowledge, not a corpus measurement; `tests/test_iac_bicep_arm.py`), 18 are drawn, 15 more have a row (network containers, interface, security group, public IP and similar `ignore` rows, a linked deployment as `opaque`), and 7 are unmapped (5 outright, plus `Microsoft.Web/sites` and `Microsoft.CognitiveServices/accounts` whose role depends on `kind`). Before the extended roles: 15 drawn, 15 with a row, 10 unmapped.

Limits: Bicep source is not parsed; parameter and variable values, `copyIndex()` names and cross-module parameter flows are not followed; a node with no subnet reference stays outside the VNet even when Azure would put it in one; `rule-engine-draw --provider azure --topology` draws subnets as containers (the drawn container carries a `kind=` token, so the Azure `subnet` style is no longer read as a node).

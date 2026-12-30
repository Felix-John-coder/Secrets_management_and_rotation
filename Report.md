# Secrets Management and Rotation: What I Built

**Author:** Felix
**Work dates:** 28 to 29 December 2026 (report written 30 December)
**Repository:** https://github.com/Felix-John-coder/Secrets_management_and_rotation
**Workflow runs:** https://github.com/Felix-John-coder/Secrets_management_and_rotation/actions

## 1. Outcome

I moved the Databricks credentials for my Streamlit app into AWS Secrets Manager (emulated with LocalStack), synced them into Kubernetes with External Secrets Operator (ESO), and automated validate, sync and verify with GitHub Actions.

Run 8 of all three workflows passed on 29 December (commit `31463d4`).

```mermaid
flowchart LR
    SM[LocalStack<br/>dev/databricks] -->|ESO| KS[K8s Secret<br/>databricks-credentials]
    KS -->|envFrom| P[my-app, 2 replicas]
    SM -->|2-sync| GH[GitHub secrets]
    R[Reloader] -->|restarts on secret change| P
    V[3-verify] -.compares hashes.-> P
```

## 2. What I implemented

| Part | My setup |
|---|---|
| Secret store | LocalStack 4.14.0 in Docker, on the minikube network (`192.168.49.100:4566`) |
| Secret | `dev/databricks` with `DATABRICKS_HOST` and `DATABRICKS_TOKEN` |
| Operator | ESO chart 3.0.0 in namespace `externalsecret` |
| Connection | `SecretStore` `aws-local` in `staging` |
| Sync | `ExternalSecret` `databricks`, refresh every 30s |
| App | Deployment `my-app`, secret loaded with `envFrom` |
| Restart | Reloader pod restarts `my-app` when the secret changes |
| Runner | Self-hosted GitHub runner in WSL |

Files: [`externalsecret.yml`](kubernete/externalsecret.yml), [`deployment.yml`](kubernete/deployment.yml), [workflows](.github/workflows/).

| Workflow | What it does |
|---|---|
| `1-validate` | Server-side dry run of the manifests; blocks `:latest` images |
| `2-sync` | Forces an ESO sync, then copies both values to this repository's GitHub secrets |
| `3-verify` | Checks every running pod has the current token by comparing hashes |

**Pinned:** LocalStack, ESO chart, AWS CLI 1.46.3, the checkout action (commit SHA) and the app image tag.

### 2.1 Run it yourself

**Prerequisites:** WSL or Linux with Docker, minikube (Docker driver), `kubectl`, Helm, Python 3 with `venv`, and `jq`. Run these from the repository root.

**1. Install the AWS tools**

```bash
python3 -m venv ~/.venvs/secrets-rotation
source ~/.venvs/secrets-rotation/bin/activate
pip install boto3 awscli==1.46.3 awscli-local
export AWS_DEFAULT_REGION=us-east-1
```

**2. Start minikube and LocalStack**

```bash
minikube start --driver=docker
docker run -d --name localstack -p 127.0.0.1:4566:4566 \
  -e SERVICES=secretsmanager localstack/localstack:4.14.0
docker network connect --ip 192.168.49.100 minikube localstack
curl http://localhost:4566/_localstack/health
```

The IP assumes minikube uses the `192.168.49.0/24` network.

**3. Install External Secrets Operator**

```bash
cat > eso-values.yml <<'VALUES'
extraEnv:
  - name: AWS_SECRETSMANAGER_ENDPOINT
    value: http://192.168.49.100:4566
VALUES

helm repo add external-secrets https://charts.external-secrets.io
helm repo add stakater https://stakater.github.io/stakater-charts
helm repo update

helm upgrade --install external-secrets external-secrets/external-secrets \
  -n externalsecret --create-namespace --version 3.0.0 \
  -f eso-values.yml --wait --timeout 10m
```

**4. Install Reloader**

Set the chart version first (`helm list -A` shows the one in use).

```bash
RELOADER_VERSION=<chart-version>
helm upgrade --install reloader stakater/reloader \
  -n reloader --create-namespace --version "$RELOADER_VERSION" --wait
```

**5. Create the namespace, ServiceAccount and credentials**

```bash
kubectl create namespace staging
kubectl create serviceaccount my-app -n staging
kubectl create secret generic aws-local-creds -n staging \
  --from-literal=access-key=test --from-literal=secret-key=test
```

**6. Create the secret**

```bash
awslocal secretsmanager create-secret \
  --name dev/databricks \
  --secret-string '{"DATABRICKS_HOST":"the-host","DATABRICKS_TOKEN":"the-token"}'
```

**7. Deploy and check**

```bash
kubectl apply -f kubernete/externalsecret.yml -f kubernete/deployment.yml -f kubernete/service.yml
kubectl get secretstore,externalsecret -n staging
kubectl rollout status deploy/my-app -n staging
kubectl port-forward -n staging svc/my-app 8501:80
```

Open `http://localhost:8501`.

**8. Change the value**

```bash
awslocal secretsmanager put-secret-value \
  --secret-id dev/databricks \
  --region us-east-1 \
  --secret-string '{"DATABRICKS_HOST":"the-host","DATABRICKS_TOKEN":"the-token"}'

kubectl get pods -n staging -w
```

ESO syncs the change and Reloader restarts the pods. For a real token, use the file method in section 5 so it stays out of shell history.

**After a reboot**

```bash
source ~/.venvs/secrets-rotation/bin/activate
export AWS_DEFAULT_REGION=us-east-1
minikube start
docker start localstack
awslocal secretsmanager list-secrets
```

If `dev/databricks` is missing, repeat step 6.

## 3. Problems I solved

| Problem | Cause | Fix |
|---|---|---|
| LocalStack `latest` requires an auth token | Change in LocalStack releases from March 2026 | Pinned the image to 4.14.0 |
| ESO `cert-controller` readiness failed and the Helm release showed `failed` | Pods were not ready before Helm stopped waiting | Upgraded the release with a longer timeout |
| Pods kept the old token after a successful sync | Environment variables are only set at container start | Added Reloader to restart pods on secret changes |
| Pods could not use `localhost` for LocalStack | LocalStack ran outside the cluster | Attached it to the minikube network |
| `SecretSyncedError` | `SecretStore` missing in `staging` | Applied it there |
| Verify: `No running pods` | Wrong label selector | Used `app.kubernetes.io/name=my-app` |
| Verify: `container app is not valid` | Wrong container name | Read the name from the deployment |

**What I learned:** ESO updates the Kubernetes Secret, but running pods keep their old environment variables until they restart. Reloader now does that restart automatically.

## 4. Pattern catalogue

| Pattern | Used in this task | Production approach |
|---|---|---|
| Per-tenant key isolation | No: one app, one secret, in `staging` | Path per tenant (`prod/<tenant>/<app>`), one IAM role and namespace each |
| Rotation cadence | Manual value update, automatic sync and restart | 90-day token lifetime, rotate every 60 days, immediately on a leak |
| Kubernetes injection | ESO with `envFrom` and Reloader | Restart on change, or mount as files and re-read |
| Serverless injection | No | AWS Parameters and Secrets Lambda Extension with a scoped execution role |

## 5. Rotation runbook: `DATABRICKS_TOKEN`

**Status: tested.** I changed the Databricks token in the secret: ESO synced it and Reloader restarted the `my-app` pods automatically. The old token stays active until step 6.

1. Create a new token:
   ```bash
   NEW_TOKEN=$(databricks tokens create --lifetime-seconds 7776000 -o json | jq -r .token_value)
   ```
2. Test it against Databricks. Stop if this fails:
   ```bash
   export AWS_DEFAULT_REGION=us-east-1
   HOST=$(awslocal secretsmanager get-secret-value --secret-id dev/databricks \
     --query SecretString --output text | jq -r .DATABRICKS_HOST)
   printf 'header = "Authorization: Bearer %s"\n' "$NEW_TOKEN" |
     curl -fsS -K - "$HOST/api/2.0/preview/scim/v2/Me" >/dev/null && echo "token OK"
   ```
3. Store it:
   ```bash
   umask 077; TMP=$(mktemp -p /dev/shm)
   printf '%s' "$NEW_TOKEN" | jq -Rs --arg h "$HOST" \
     '{DATABRICKS_HOST:$h, DATABRICKS_TOKEN:.}' > "$TMP"
   awslocal secretsmanager put-secret-value --secret-id dev/databricks --secret-string "file://$TMP"
   rm -f "$TMP"; unset NEW_TOKEN
   ```
4. Sync: `gh workflow run 2-sync.yml`, then `gh run watch`.
5. Reloader restarts the pods automatically once ESO syncs. Watch the rollout, then verify:
   ```bash
   kubectl rollout status deploy/my-app -n staging
   gh workflow run 3-verify.yml
   ```
6. Run one CI/CD job against Databricks, then revoke the old token:
   ```bash
   databricks tokens list
   databricks tokens delete <OLD_TOKEN_ID>
   ```

**Rollback before step 6:** move `AWSCURRENT` back to the previous version, then repeat steps 4 and 5. Reloader restarts the pods again.

```bash
awslocal secretsmanager list-secret-version-ids --secret-id dev/databricks
awslocal secretsmanager update-secret-version-stage --secret-id dev/databricks \
  --version-stage AWSCURRENT --move-to-version-id <PREVIOUS_ID> --remove-from-version-id <CURRENT_ID>
```

## 6. Tool comparison

I used AWS Secrets Manager (emulated). Vault and Doppler were compared from published information only.

| | AWS Secrets Manager | HashiCorp Vault | Doppler |
|---|---|---|---|
| Cost | $0.40 per secret/month + $0.05 per 10,000 calls | Community free of licence fees; HCP from about $1.58/hour + $73 per client/month | 3 users free, then $8 each; Team $21 per user/month |
| Ops burden | Low | High when self-hosted | Low |
| Multi-cloud | Tied to AWS IAM | Strongest | Good |

Prices checked 30 December 2026: [AWS](https://aws.amazon.com/secrets-manager/pricing/), [Vault](https://securityopswire.com/hashicorp-vault-alternatives/), [Doppler](https://devshot.co/reviews/doppler-review). The Vault and Doppler sources are third-party.

**Choice:** AWS Secrets Manager, because it fits an AWS/EKS target without running a Vault cluster.

## 7. Limitations and next steps

| Limitation today | Next step |
|---|---|
| Secrets Manager is emulated, so IAM and KMS are untested | Move to real AWS Secrets Manager with a customer managed KMS key, provisioned with Terraform |
| ESO uses static dummy keys | Run on EKS with Pod Identity and a policy limited to the secret ARN |
| CI depends on a long-lived Databricks token | Use Databricks workload identity federation with GitHub OIDC |
| `2-sync` updates only this repository's GitHub secrets | Target the CI/CD pipeline repository and test a rotation there |
| A failed sync raises no alert | Scrape ESO metrics with Prometheus and alert on unready `ExternalSecret`s |
| Manifests are applied by hand | Deploy ESO, Reloader and the app with ArgoCD |
| `eso-values.yml` and the ServiceAccount manifest are not committed | Commit both |
| `kubernete/test.py` prints a password value | Remove the file |
| Rotation downtime has not been measured | Send continuous requests during a rotation and record failures |

## 8. Evidence


## `AWSCURRENT` and `AWSPREVIOUS` versions

![Secrets Management Architecture](DOCS/image.png)

### SecretStore `Valid` and ExternalSecret `SecretSynced`
![Secrets Management Architecture](DOCS/secret.png)

### run of all three workflows passing

![Secrets Management Architecture](DOCS/workflow.png)

 ### `Images of deployment, services and other` runing 

 ![Secrets Management Architecture](DOCS/pod.png)

 ### Images showind localstack runing
 
 ![Secrets Management Architecture](DOCS/container.png)
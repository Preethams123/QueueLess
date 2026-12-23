# QueueLess — Unified Jenkins CI/CD Pipeline

QueueLess is a virtual queue and token management web application built with **HTML, CSS, JavaScript, Python Flask, and PostgreSQL**, containerized with **Docker**, and deployed to **Kubernetes (k3s / kubeadm on AWS EC2 or Azure VM)** through a single **Jenkins** CI/CD pipeline.

---

## Project Structure

```text
.
├── app/
│   ├── __init__.py          # Flask app factory
│   ├── config.py            # Environment configuration
│   ├── db.py                # PostgreSQL repository & schema initialization
│   ├── routes.py            # UI + REST API + /health endpoint
│   ├── static/
│   │   ├── css/styles.css
│   │   └── js/app.js
│   └── templates/index.html
├── db/
│   └── init.sql             # PostgreSQL schema & seed data
├── k8s/
│   ├── namespace.yaml       # 'queueless' namespace
│   ├── configmap.yaml       # Non-secret app & DB settings
│   ├── secret.yaml          # Template secret (override for production)
│   ├── postgres.yaml        # PostgreSQL PVC, Deployment, ClusterIP Service
│   └── app.yaml             # QueueLess Deployment (2 replicas) & NodePort Service (30080)
├── tests/
│   ├── conftest.py
│   ├── fakes.py             # In-memory test double for unit tests
│   ├── test_app.py          # Flask API & UI route tests
│   └── test_postgres_store.py
├── Dockerfile
├── Jenkinsfile              # Single unified 7-stage CI/CD pipeline
├── docker-compose.yml       # Local full-stack environment
├── requirements.txt
└── wsgi.py                  # Gunicorn entrypoint
```

---

## Jenkins CI/CD Pipeline Stages

Defined in `Jenkinsfile`:

1. **Source**: Checks out code from GitHub and generates `<BUILD_NUMBER>-<SHORT_GIT_SHA>` as the image tag.
2. **Build**: Creates a Python virtual environment, installs dependencies from `requirements.txt`, and byte-compiles the source.
3. **Test**: Runs `pytest -v --junitxml=reports/junit.xml` and publishes JUnit results.
4. **Package**: Builds `<DOCKER_HUB_REPO>:<IMAGE_TAG>` and `:latest` with Docker.
5. **Push**: Authenticates using Jenkins credential `dockerhub-creds` and pushes both tags to Docker Hub.
6. **Deploy**: Uses Jenkins credential `kubeconfig` to apply Kubernetes manifests (`namespace`, `configmap`, checking that the secret exists, `postgres`, `queueless-web` with the newly built image tag, and NodePort service) and waits for rollout completion.
7. **Verify**: Inspects pods/services/endpoints and executes an in-cluster HTTP check against `http://queueless-web.queueless.svc.cluster.local/health`.

---

## Local Development & Testing

### Run Unit Tests

```bash
python -m unittest discover -s tests -t . -v
# or with pytest:
pytest -v
```

### Run Full Stack Locally with Docker Compose

```bash
docker compose up --build
```

Open `http://localhost:5000` (health check at `http://localhost:5000/health`).

---

## Jenkins & Kubernetes VM Setup (AWS EC2 / Azure VM)

### 1. Provision the Host VM

Install on your Ubuntu VM (or separate Jenkins + Kubernetes VMs):

- **Docker Engine** (add the `jenkins` user to the `docker` group: `sudo usermod -aG docker jenkins && sudo systemctl restart jenkins`)
- **Python 3 + `python3-venv`** (`sudo apt-get install -y python3 python3-venv`)
- **Kubernetes (`k3s` recommended for single/small VM clusters, or `kubeadm`)**:
  ```bash
  curl -sfL https://get.k3s.io | sh -
  ```
- **Jenkins** (LTS) with plugins:
  - `Pipeline`
  - `Git` / `GitHub`
  - `Credentials Binding`
  - `JUnit`

### 2. Configure Jenkins Credentials

In **Manage Jenkins → Credentials → System → Global credentials**:

| Credential ID | Kind | Value |
| --- | --- | --- |
| `dockerhub-creds` | Username with password | Docker Hub username and access token/password |
| `kubeconfig` | Secret file | Your cluster kubeconfig file (e.g. `/etc/rancher/k3s/k3s.yaml`, with `server:` pointing to the VM IP if Jenkins is remote) |

### 3. Secret Setup (Required)

Before the first pipeline deploy, create the Kubernetes secret. The pipeline stops at Deploy if it is missing:

```bash
kubectl apply -f k8s/namespace.yaml
kubectl create secret generic queueless-secret -n queueless \
  --from-literal=POSTGRES_PASSWORD='your-strong-db-password' \
  --from-literal=SECRET_KEY='your-random-flask-secret-key' \
  --from-literal=STAFF_PASSWORD='your-staff-password' \
  --from-literal=DATABASE_URL='postgresql://queueless:your-strong-db-password@postgres:5432/queueless'
```

### 4. Create the Jenkins Pipeline Job

1. Create a **Pipeline** job in Jenkins.
2. Under **Build Triggers**, enable **GitHub hook trigger for GITScm polling** (and add a GitHub webhook pointing to `http://<JENKINS_URL>/github-webhook/`).
3. Under **Pipeline → Definition**, choose **Pipeline script from SCM → Git**, point to your GitHub repo, and keep Script Path as `Jenkinsfile`.
4. Run **Build with Parameters** and set `DOCKER_HUB_REPO` to `<your-dockerhub-username>/queueless`.

### 5. Access the Deployed App

Open TCP port **`30080`** in your AWS Security Group / Azure Network Security Group, then visit:

```text
http://<VM_PUBLIC_IP>:30080
```


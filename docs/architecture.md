\# QueueLess — System Architecture



\## 1. Architecture Overview



QueueLess follows a containerized application architecture with an automated CI/CD deployment workflow.



The system consists of five major layers:



1\. Source Code Management

2\. CI/CD Automation

3\. Containerization and Image Registry

4\. Kubernetes Orchestration

5\. Application and Database



\## 2. System Workflow



Developer

↓

Git Repository (GitHub)

↓

GitHub Webhook

↓

ngrok Public HTTPS Tunnel

↓

Jenkins CI/CD Pipeline

↓

Build and Automated Testing

↓

Docker Image Creation

↓

Docker Hub Image Registry

↓

Kubernetes Deployment

↓

QueueLess Flask Application

↓

PostgreSQL Database



\## 3. Component Architecture



\### GitHub

Stores application source code and configuration files. Push events trigger the Jenkins pipeline through a webhook.



\### ngrok

Provides a public HTTPS endpoint that forwards GitHub webhook requests to the locally running Jenkins server.



\### Jenkins

Automates source retrieval, dependency installation, testing, Docker image creation, image publishing, Kubernetes deployment and health verification.



\### Docker

Packages the Flask application and its dependencies into a container image.



\### Docker Hub

Stores versioned application images so Kubernetes can retrieve them during deployment.



\### Kubernetes

Manages application containers using deployments, pods, services, persistent storage and configuration resources.



\### Flask Application

Runs the QueueLess web application using Gunicorn on container port 5000.



\### PostgreSQL

Stores application data and is deployed separately from the web application.



\## 4. Kubernetes Architecture



Namespace: `queueless`



| Resource | Configuration |

|---|---|

| Web Deployment | 2 replicas |

| PostgreSQL Deployment | 1 replica |

| Web Service | NodePort |

| PostgreSQL Service | ClusterIP |

| Application port | 5000 |

| Service port | 80 |

| NodePort | 30080 |

| Database port | 5432 |

| Persistent storage | PVC |



\## 5. Deployment and Communication



The browser communicates with the QueueLess web service. Kubernetes routes incoming requests to one of the available web application pods.



The Flask application communicates with PostgreSQL through the internal Kubernetes PostgreSQL Service.



Jenkins deploys updated application images and waits for the Kubernetes rollout to complete.



\## 6. Health Monitoring



The application exposes a `/health` endpoint.



A successful response indicates that the web application is responding and database connectivity is available.



\## 7. Architecture Summary



The architecture separates application execution, database storage, CI/CD automation and container orchestration.



This improves deployment consistency, supports multiple application replicas and enables automated application updates.


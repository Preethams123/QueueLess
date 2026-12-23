\# QueueLess — Technical Documentation



\## 1. Project Overview



QueueLess is a web application deployed using an automated Continuous Integration and Continuous Deployment (CI/CD) pipeline.



The project integrates GitHub, Jenkins, Docker, Docker Hub and Kubernetes to automate source-code retrieval, application building, testing, container image creation and deployment.



\## 2. Technologies Used



| Technology | Purpose |

|---|---|

| Python | Application development |

| Flask | Web application framework |

| PostgreSQL | Relational database |

| Git | Version control |

| GitHub | Source-code repository |

| ngrok | Public HTTPS tunnel for local Jenkins |

| Jenkins | CI/CD automation |

| Docker | Application containerization |

| Docker Hub | Container image registry |

| Kubernetes | Container orchestration |

| pytest | Automated testing |



\## 3. Source Code Management



The project source code is maintained in GitHub.



Repository: https://github.com/Preethams123/QueueLess



Branch: `main`



Developers commit and push changes to GitHub. A configured GitHub webhook sends a notification to Jenkins whenever a push event occurs.



\## 4. Webhook Integration



Jenkins runs locally on port 8080. Since GitHub cannot directly access localhost, ngrok provides a public HTTPS endpoint.



The webhook endpoint is:



`/github-webhook/`



GitHub sends push-event notifications to the ngrok URL, which forwards requests to the local Jenkins server.



\## 5. Jenkins CI/CD Pipeline



The Jenkins pipeline is defined in the project's `Jenkinsfile`.



\### 5.1 Source



Jenkins retrieves the latest source code from the GitHub main branch and identifies the commit.



\### 5.2 Build



Jenkins creates a Python virtual environment, installs dependencies from `requirements.txt` and compiles the Python source files.



\### 5.3 Test



The pipeline executes automated tests using pytest and publishes test results in Jenkins using a JUnit report.



\### 5.4 Package



Docker builds a container image for the QueueLess application.



The image is tagged using the Jenkins build number and Git commit identifier.



\### 5.5 Push



Jenkins authenticates with Docker Hub using stored Jenkins credentials and pushes the versioned image and latest tag.



Docker Hub repository:



`preethams123/queueless`



\### 5.6 Deploy



Jenkins connects to the Docker Desktop Kubernetes cluster.



It applies the namespace and ConfigMap, verifies the required database Secret, deploys PostgreSQL resources and updates the QueueLess web deployment with the newly built Docker image.



\### 5.7 Verify



Jenkins checks the Kubernetes deployment, pods, services and endpoints.



It also sends a request to the application's `/health` endpoint from within the Kubernetes cluster to verify application and database connectivity.



\## 6. Docker Configuration



Docker packages the Flask application and its dependencies into a portable container image.



The project includes:



\- `Dockerfile`

\- `docker-compose.yml`

\- `.dockerignore`



Docker Compose is also used to run the application and PostgreSQL locally.



\## 7. Docker Hub



Docker Hub stores the application images created by Jenkins.



Example image tag:



`preethams123/queueless:9-829fdd9`



Kubernetes uses the versioned image when updating the web deployment.



\## 8. Kubernetes Deployment



The project uses the Kubernetes namespace `queueless`.



The deployment contains:



\- QueueLess web deployment with two replicas.

\- PostgreSQL deployment with one replica.

\- QueueLess web Service.

\- PostgreSQL Service.

\- PostgreSQL PersistentVolumeClaim.

\- ConfigMap.

\- Kubernetes Secret.



The QueueLess web Service exposes port 80 and forwards traffic to application container port 5000.



The PostgreSQL Service exposes port 5432.



\## 9. Application Health Verification



The application provides a `/health` endpoint.



Expected response:



`{"status":"healthy","database":"connected"}`



This verifies that the application is responding and that database connectivity is available.



\## 10. Verified Implementation Results



The project was successfully tested using Jenkins Build #8 and Build #9.



\- Build #8 completed successfully.

\- 22 automated tests passed in Build #8.

\- Docker image creation and Docker Hub push succeeded.

\- Build #9 was automatically triggered by a GitHub push webhook and completed successfully.

\- Kubernetes deployed image `preethams123/queueless:9-829fdd9`.

\- Two QueueLess web replicas were running.

\- PostgreSQL was running.

\- Kubernetes rollout completed successfully.

\- Application health verification returned a healthy status with database connectivity.



\## 11. Local Access



| Component | Address |

|---|---|

| QueueLess Docker Compose | http://localhost:5000 |

| QueueLess Kubernetes | http://localhost:8082 |

| Jenkins | http://localhost:8080 |

| ngrok dashboard | http://127.0.0.1:4040 |



The Kubernetes application address requires an active port-forward process.



\## 12. Limitations and Security Considerations



\- The local Kubernetes cluster depends on Docker Desktop running on the host machine.

\- The ngrok tunnel must remain active for GitHub webhook delivery.

\- The local Jenkins Kubernetes configuration currently uses TLS verification bypass and should be hardened before production use.

\- Credentials must be stored securely and must not be committed to GitHub.

\- The current setup is a local academic implementation, not a production-hosted deployment.



\## 13. Conclusion



QueueLess demonstrates an automated CI/CD workflow integrating source-code management, automated testing, Docker containerization, image distribution and Kubernetes deployment.



The pipeline reduces manual deployment effort and provides automated verification of application availability and database connectivity.


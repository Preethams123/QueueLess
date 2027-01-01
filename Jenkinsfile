pipeline {
    agent any

    options {
        timestamps()
        buildDiscarder(logRotator(numToKeepStr: '15'))
        disableConcurrentBuilds()
    }

    triggers {
        pollSCM('* * * * *')
    }

    parameters {
        string(
            name: 'DOCKER_HUB_REPO',
            defaultValue: 'preethams123/queueless',
            description: 'Docker Hub repository (username/image) where QueueLess images are pushed'
        )
    }

    environment {
        IMAGE_NAME = "${params.DOCKER_HUB_REPO}"
        VENV_DIR   = ".venv"
        // Must match the namespace written in k8s/*.yaml
        K8S_NAMESPACE = "queueless"
    }

    stages {
        stage('Source') {
            steps {
                checkout scm
                script {
                    def shortSha = sh(
                        script: 'git rev-parse --short HEAD',
                        returnStdout: true
                    ).trim()
                    env.IMAGE_TAG = "${env.BUILD_NUMBER}-${shortSha}"
                }
                echo "Checked out commit for image tag: ${env.IMAGE_TAG}"
            }
        }

        stage('Build') {
            steps {
                sh '''
                    set -e
                    python3 -m venv "${VENV_DIR}"
                    "${VENV_DIR}/bin/pip" install --upgrade pip
                    "${VENV_DIR}/bin/pip" install -r requirements.txt
                    "${VENV_DIR}/bin/python" -m compileall -q app wsgi.py tests
                '''
            }
        }

        stage('Test') {
            steps {
                sh '''
                    set -e
                    mkdir -p reports
                    "${VENV_DIR}/bin/pytest" -v --junitxml=reports/junit.xml
                '''
            }
        }

        stage('Package') {
            steps {
                sh '''
                    set -e
                    docker build \
                        -t "${IMAGE_NAME}:${IMAGE_TAG}" \
                        -t "${IMAGE_NAME}:latest" .
                '''
            }
        }

        stage('Push') {
            steps {
                withCredentials([usernamePassword(
                    credentialsId: 'dockerhub-creds',
                    usernameVariable: 'DOCKER_USER',
                    passwordVariable: 'DOCKER_PASS'
                )]) {
                    sh '''
                        set -e
                        echo "${DOCKER_PASS}" | docker login -u "${DOCKER_USER}" --password-stdin
                        docker push "${IMAGE_NAME}:${IMAGE_TAG}"
                        docker push "${IMAGE_NAME}:latest"
                    '''
                }
            }
        }


stage('Deploy') {
    steps {
        withCredentials([file(
        credentialsId: 'kubeconfig',
        variable: 'KUBECONFIG'
        )]) {
            sh '''
                set -e

                echo "========== Kubernetes Diagnostics =========="

                echo "Current context:"
                kubectl config current-context

                echo "Kubernetes API server:"
                kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}'
                echo ""
		echo "TLS server name:"
                kubectl config view --minify -o jsonpath='{.clusters[0].cluster.tls-server-name}'
                echo ""
                echo "Testing Kubernetes API:"
                kubectl get --raw=/version

                echo "========== Deploying QueueLess =========="

                kubectl apply -f k8s/namespace.yaml
                kubectl apply -f k8s/configmap.yaml

                if ! kubectl get secret queueless-secret -n "${K8S_NAMESPACE}" >/dev/null; then
                    echo "Could not read queueless-secret. Create it first (README, step 3)."
                    exit 1
                fi

                kubectl apply -f k8s/postgres.yaml

                kubectl rollout status deployment/postgres \
                    -n "${K8S_NAMESPACE}" --timeout=180s

                sed "s|DOCKER_IMAGE_PLACEHOLDER|${IMAGE_NAME}:${IMAGE_TAG}|g" k8s/app.yaml \
                    | kubectl apply -f -

                kubectl rollout status deployment/queueless-web \
                    -n "${K8S_NAMESPACE}" --timeout=180s
            '''
        }
    }
}


        stage('Verify') {
            steps {
                withCredentials([file(
                    credentialsId: 'kubeconfig',
                    variable: 'KUBECONFIG'
                )]) {
                    sh '''
                        set -e
                        kubectl get pods,svc,endpoints -n "${K8S_NAMESPACE}" -o wide

                        kubectl run "queueless-verify-${BUILD_NUMBER}" \
                            --rm -i --restart=Never \
                            -n "${K8S_NAMESPACE}" \
                            --image=curlimages/curl:8.10.1 \
                            -- curl -fsS "http://queueless-web.${K8S_NAMESPACE}.svc.cluster.local/health"
                    '''
                }
            }
        }
    }

    post {
        always {
            junit allowEmptyResults: true, testResults: 'reports/junit.xml'
            sh '''
                docker logout || true
                docker image prune -f >/dev/null 2>&1 || true
            '''
        }
        success {
            echo "QueueLess pipeline succeeded. Deployed ${IMAGE_NAME}:${IMAGE_TAG} to namespace ${env.K8S_NAMESPACE}."
        }
        failure {
            echo "QueueLess pipeline failed. Check stage logs and pod status."
        }
    }
}

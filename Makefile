# Variables
IMAGE_NAME = llmbot
CONTAINER_NAME = llmbot_container
DOCKER_FILE = Dockerfile

# Build the Docker image
build:
	@echo "Building Docker image..."
	docker build -t $(IMAGE_NAME) -f $(DOCKER_FILE) .

# Run the container
run:
	@echo "Running container..."
	@mkdir -p data
	docker run -d --name $(CONTAINER_NAME) --restart unless-stopped -p 28155:5555 \
		--env-file .env \
		-v $(CURDIR)/data:/app/data \
		$(IMAGE_NAME)

# Obtener tokens nuevos de Twitch (login con la cuenta del bot).
# Desde tu ordenador: ssh -L 3000:localhost:3000 docker, y luego make twitch-login
twitch-login: build
	@mkdir -p data
	docker run --rm -it --env-file .env -v $(CURDIR)/data:/app/data \
		-p 127.0.0.1:3000:3000 $(IMAGE_NAME) python twitch_auth.py login

# Comprobar si el token de Twitch guardado es válido
twitch-status:
	docker run --rm --env-file .env -v $(CURDIR)/data:/app/data $(IMAGE_NAME) python twitch_auth.py status

# Stop and remove the container
stop:
	@echo "Stopping container..."
	-docker stop $(CONTAINER_NAME)
	@echo "Removing container..."
	-docker rm $(CONTAINER_NAME)

# Restart the container (stop, remove, build and run)
restart: stop build run

# Show container logs
logs:
	docker logs -f $(CONTAINER_NAME)

# Execute bash inside container
shell:
	docker exec -it $(CONTAINER_NAME) bash

# Build and run the container
up: build run

# Clean everything (stop and remove container, remove image)
clean: stop
	@echo "Removing image..."
	-docker rmi $(IMAGE_NAME)

# Show container status
status:
	@echo "Container status:"
	@docker ps -a | grep $(CONTAINER_NAME) || echo "Container not found"

# Help command
help:
	@echo "Available commands:"
	@echo "  make build     - Build the Docker image"
	@echo "  make run       - Run the container"
	@echo "  make stop      - Stop and remove the container"
	@echo "  make restart   - Restart the container"
	@echo "  make logs      - Show container logs"
	@echo "  make shell     - Execute bash inside container"
	@echo "  make up        - Build and run the container"
	@echo "  make clean     - Clean everything"
	@echo "  make status    - Show container status"
	@echo "  make twitch-login  - Obtener tokens nuevos de Twitch"
	@echo "  make twitch-status - Comprobar el token de Twitch"
	@echo "  make help      - Show this help message"

.PHONY: build run stop restart logs shell up clean status help twitch-login twitch-status

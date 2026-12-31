<h1>SQS Explorer</h1>
<p>
  A modern, privacy-focused web interface for visualizing and exploring AWS SQS queues
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.12+-blue.svg" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/Django-6.1+-green.svg" alt="Django 6.1+">
  <img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="MIT License">
  <img src="https://img.shields.io/badge/AWS-SQS-orange.svg" alt="AWS SQS">
</p>

---

## Features

### Core Features
- **Privacy-First Design** — AWS credentials are stored only in browser sessions and automatically cleared when you close the browser. No server-side credential storage.
- **Multi-Connection Support** — Connect to multiple AWS accounts and regions simultaneously from a single dashboard.
- **Modern Dark UI** — Clean, responsive dark theme interface built with modern CSS.

### Queue Management
- **Queue Overview** — View all your SQS queues with message counts, status indicators, and quick actions.
- **Queue Details** — Deep dive into queue configuration including visibility timeout, retention period, max message size, and more.
- **Create Queues** — Create new standard or FIFO queues directly from the Playground with configurable settings.
- **Delete Queues** — Remove queues with confirmation dialogs to prevent accidental deletion.
- **Dead Letter Queue Insights** — Automatically detect and display DLQ associations with message counts.

### Message Operations
- **Message Preview** — Peek at messages in queues without consuming them (1-second visibility timeout).
- **Send Messages** — Send individual messages with optional delay and FIFO-specific parameters (MessageGroupId, MessageDeduplicationId).
- **Bulk Send** — Send up to 10,000 sample messages for stress testing with auto-generated JSON payloads.
- **Poll Messages** — Receive messages with configurable batch size (1-10) and optional auto-delete after receiving.
- **Load More Pagination** — Load additional messages beyond the initial 10 with deduplication.
- **JSON Syntax Highlighting** — Message bodies are formatted with syntax highlighting for easy reading.
- **Copy to Clipboard** — One-click copy for message bodies and Python code snippets.

### Developer Tools
- **Python Code Snippets** — Ready-to-use boto3 code for all operations (setup, create, send, receive, delete, purge).
- **Real-Time Refresh** — AJAX-powered refresh buttons to update queue stats without page reloads.
- **Queue Configuration Display** — View all queue attributes including ARN, URL, visibility timeout, and retention settings.

### Playground
- **Interactive Testing** — Send messages, poll queues, and test SQS operations in a dedicated playground environment.
- **Queue Selector** — Quickly switch between queues for testing different configurations.
- **FIFO Support** — Automatic detection and UI adaptation for FIFO queues.

---

## Quick Start

### Prerequisites

- Python 3.12 or higher
- pip or uv package manager
- AWS IAM credentials with SQS access

### Installation

```bash
# Clone the repository
git clone https://github.com/yesabhishek/sqs-explorer.git
cd sqs-explorer

# Create virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Run migrations (for session storage)
python manage.py migrate

# Start the development server
python manage.py runserver
```

Open your browser and navigate to `http://localhost:8000`

---

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `DJANGO_SECRET_KEY` | Django secret key for production | Auto-generated |
| `DEBUG` | Enable debug mode | `True` |
| `ALLOWED_HOSTS` | Comma-separated allowed hosts | `localhost,127.0.0.1` |

### AWS IAM Permissions

Your AWS IAM user/role needs the following minimum permissions:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "sqs:ListQueues",
        "sqs:GetQueueAttributes",
        "sqs:GetQueueUrl",
        "sqs:ReceiveMessage"
      ],
      "Resource": "*"
    }
  ]
}
```

> **Note**: For production, restrict the `Resource` to specific queue ARNs.

---

## Project Structure

```
sqs-explorer/
├── explorer/                 # Main Django app
│   ├── services/            # AWS SQS service layer
│   │   └── sqs_service.py   # SQS API wrapper with boto3
│   ├── templates/           # Django HTML templates
│   │   └── explorer/
│   │       ├── base.html
│   │       ├── dashboard.html
│   │       ├── queue_list.html
│   │       ├── queue_details.html
│   │       └── add_connection.html
│   ├── static/              # CSS and JavaScript files
│   ├── views.py             # View functions
│   └── urls.py              # URL routing
├── sqs_explorer/            # Django project settings
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
├── manage.py
├── requirements.txt
└── pyproject.toml
```

---

## Docker Deployment

### Build and Run with Docker

```dockerfile
# Dockerfile
FROM python:3.15-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "gunicorn>=27.0.1,<28"

# Copy application
COPY . .

# Collect static files
RUN python manage.py collectstatic --noinput

# Run migrations
RUN python manage.py migrate

EXPOSE 8000

CMD ["gunicorn", "--bind", "0.0.0.0:8000", "sqs_explorer.wsgi:application"]
```

```bash
# Build the image
docker build -t sqs-explorer .

# Run the container
docker run -d \
  -p 8000:8000 \
  -e DJANGO_SECRET_KEY="your-secret-key-here" \
  -e DEBUG="False" \
  -e ALLOWED_HOSTS="your-domain.com,localhost" \
  --name sqs-explorer \
  sqs-explorer
```

### Docker Compose

```yaml
# docker-compose.yml
version: '3.8'

services:
  web:
    build: .
    ports:
      - "8000:8000"
    environment:
      - DJANGO_SECRET_KEY=${DJANGO_SECRET_KEY}
      - DEBUG=False
      - ALLOWED_HOSTS=${ALLOWED_HOSTS:-localhost}
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8000/"]
      interval: 30s
      timeout: 10s
      retries: 3
```

---

## Self-Hosted Cloud Deployment

### AWS EC2 / Lightsail

```bash
# 1. Launch an EC2 instance (Ubuntu 22.04 recommended)
# 2. SSH into your instance

# Install dependencies
sudo apt update
sudo apt install -y python3.12 python3.12-venv python3-pip nginx

# Clone and setup
git clone https://github.com/yesabhishek/sqs-explorer.git
cd sqs-explorer
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt gunicorn

# Configure environment
export DJANGO_SECRET_KEY="$(python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())')"
export DEBUG=False
export ALLOWED_HOSTS="your-domain.com,your-ec2-ip"

# Run migrations and collect static
python manage.py migrate
python manage.py collectstatic --noinput

# Create systemd service
sudo tee /etc/systemd/system/sqs-explorer.service << EOF
[Unit]
Description=SQS Explorer
After=network.target

[Service]
User=$USER
WorkingDirectory=$(pwd)
Environment="DJANGO_SECRET_KEY=$DJANGO_SECRET_KEY"
Environment="DEBUG=False"
Environment="ALLOWED_HOSTS=$ALLOWED_HOSTS"
ExecStart=$(pwd)/.venv/bin/gunicorn --workers 3 --bind 127.0.0.1:8000 sqs_explorer.wsgi:application
Restart=always

[Install]
WantedBy=multi-user.target
EOF

# Start service
sudo systemctl daemon-reload
sudo systemctl enable sqs-explorer
sudo systemctl start sqs-explorer
```

### Nginx Reverse Proxy

```nginx
# /etc/nginx/sites-available/sqs-explorer
server {
    listen 80;
    server_name your-domain.com;

    location /static/ {
        alias /path/to/sqs-explorer/staticfiles/;
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
# Enable site
sudo ln -s /etc/nginx/sites-available/sqs-explorer /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

### DigitalOcean App Platform

1. Fork/clone this repository to your GitHub account
2. Create a new App in DigitalOcean App Platform
3. Connect your GitHub repository
4. Set the following:
   - **Build Command**: `pip install -r requirements.txt && python manage.py collectstatic --noinput`
   - **Run Command**: `gunicorn --worker-tmp-dir /dev/shm sqs_explorer.wsgi`
5. Add environment variables:
   - `DJANGO_SECRET_KEY`
   - `DEBUG=False`
   - `ALLOWED_HOSTS=your-app.ondigitalocean.app`

### Railway / Render / Fly.io

These platforms auto-detect Python apps. Simply:

1. Push your code to GitHub
2. Connect your repository to the platform
3. Set the required environment variables
4. Deploy!

**Procfile** (optional, for Heroku-style platforms):
```
web: gunicorn sqs_explorer.wsgi --log-file -
```

---

## Security Considerations

### For Production Deployments

1. **Always use HTTPS** — Set up SSL/TLS certificates (Let's Encrypt is free)

2. **Set a strong SECRET_KEY** — Generate using:
   ```bash
   python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())'
   ```

3. **Restrict ALLOWED_HOSTS** — Only include your actual domain names

4. **Use secure cookies** — Add to `settings.py` for production:
   ```python
   SESSION_COOKIE_SECURE = True
   CSRF_COOKIE_SECURE = True
   ```

5. **Network Security** — Run behind a VPN or restrict access via firewall rules if only used internally

6. **Credentials Never Stored** — By design, AWS credentials are only stored in signed browser session cookies and cleared on browser close

---

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Dashboard with all connections |
| `/connections/add/` | GET, POST | Add new AWS connection |
| `/connections/<id>/remove/` | POST | Remove a connection |
| `/connections/<id>/queues/` | GET | List all queues for a connection |
| `/queues/<id>/<queue_url>/` | GET | Queue details and messages |
| `/queues/<id>/<queue_url>/refresh/` | POST | AJAX refresh queue data |
| `/connections/test/` | POST | Test connection without saving |

---

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add some amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

---

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

---

## Acknowledgments

- Built with [Django](https://www.djangoproject.com/)
- AWS SDK by [boto3](https://boto3.amazonaws.com/v1/documentation/api/latest/index.html)
- Icons and design inspiration from AWS Console

---

<p align="center">
  Made with love for the AWS community
</p>

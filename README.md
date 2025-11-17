# Dating AI Backend (dating-ai-be)


## Project Description
dating-ai-be is the backend service for a dating AI application. It allows users to create customizable AI personas (avatars), chat with them in real-time, make voice calls, and manage subscriptions. The backend is built with Django and supports REST APIs, WebSocket communication, and integration with various third-party services.

## Features
- User authentication and authorization using JWT
- Persona creation with customizable traits (age, style, voice, etc.)
- Real-time chat with AI personas using WebSockets
- Voice call support using WebRTC
- Image generation for avatars
- Push notifications via Firebase Cloud Messaging (FCM)
- Subscription and transaction management
- Integration with OpenAI API for AI functionalities
- Google OAuth and Google Play services integration

## Tech Stack
- Python 3.x 
- Django 5.2.4
- Django REST Framework
- Django Channels (WebSocket support)
- PostgreSQL
- Celery (for asynchronous tasks)
- Redis (recommended for Celery broker)
- Firebase Cloud Messaging (FCM)
- OpenAI API
- Google APIs (OAuth, Play services)
- WebRTC for voice calls

## Prerequisites
- Python 3.8 or higher
- PostgreSQL database
- Redis server (for Celery task queue)
- Google service account JSON file for Google APIs
- Access to OpenAI API key
- Firebase project with server key for FCM

## Installation

1. Clone the repository:
   ```bash
   git clone <repository-url>
   cd dating-ai-be
   ```

2. Create and activate a virtual environment:
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

4. Set up environment variables:
   Create a `.env` file in the root directory with the following variables:
   ```
   cp .env.example .env
   ```

5. Place your Google service account JSON file in the root directory as `google_service_account.json`.

## Database Setup

1. Ensure PostgreSQL is running and the database specified in `.env` exists.
2. Run migrations:
   ```bash
   python manage.py migrate
   ```

3. (Optional) Create a superuser for admin access:
   ```bash
   python manage.py createsuperuser
   ```

## Running the Project

1. Start the Django development server:
   ```bash
   python manage.py runserver
   ```

2. For WebSocket support, ensure ASGI server is used (Django Channels is configured).
   ```bash
   daphne -b 0.0.0.0 -p 8000 backend.asgi:application
   ```


3. To run Celery worker for async tasks:
   ```bash
   celery -A dating_ai_be worker -l info
   ```
   
4. To run Celery beat for scheduled tasks:
   ```bash
   celery -A backend beat -l info
   ```

## After All Setup 

1. Run collectstatic command:
   ```bash
    python manage.py collectstatic
   ```

## API Overview

- REST API endpoints are available  (e.g., authentication, personas, chat).
- WebSocket endpoint for chat is configured in `chat.routing`.
- Authentication uses JWT tokens.
- Refer to the API documentation or source code for detailed endpoint info.

## Deployment Notes

- Use a production-ready ASGI server like Daphne or Uvicorn.
- Configure environment variables securely.
- Use HTTPS and proper security settings.
- Set up Redis for Celery broker in production.
- Configure static and media files serving.

## Contributing

Contributions are welcome! Please fork the repository and create a pull request with your changes.

---

This README provides a comprehensive overview of the dating-ai-be backend project, including setup, installation, and running instructions.

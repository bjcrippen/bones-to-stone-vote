FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY vote_server.py review-v2.html poll.html vote-config.js ./
COPY concept ./concept
COPY gifs ./gifs
COPY icons ./icons
COPY screenshots ./screenshots
ENV PORT=8080
ENV HOST=0.0.0.0
ENV VOTE_DATA_DIR=/data
EXPOSE 8080
CMD gunicorn --bind 0.0.0.0:$PORT vote_server:app

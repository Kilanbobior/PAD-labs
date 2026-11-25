# Фронтенд (не микросервис — по заданию UI не считается): статика + reverse proxy на API Gateway.
FROM nginx:1.27-alpine
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY frontend/index.html frontend/styles.css frontend/app.js /usr/share/nginx/html/
EXPOSE 80

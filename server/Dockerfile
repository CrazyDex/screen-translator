FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY st_server ./st_server
ENV ST_DB=/data/st.db
VOLUME /data
EXPOSE 8080
CMD ["uvicorn", "st_server.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]

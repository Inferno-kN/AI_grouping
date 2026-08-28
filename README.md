# Phrase Grouper

Сервис принимает список ключевых фраз, отправляет их в LLM и возвращает группы с названиями по выбранному принципу группировки.

## Запуск

1. Установить зависимости:

```powershell
pip install -r requirements.txt
```

2. Запустить Ollama или другой LLM-сервер.

По умолчанию сервис ходит в:

```text
http://localhost:11434/api/generate
```

Модель по умолчанию:

```text
llama2
```

Можно переопределить:

```powershell
$env:LLM_API_URL = "http://localhost:11434/api/generate"
$env:LLM_MODEL = "qwen2.5:7b"
$env:LLM_TIMEOUT = "180"
```

3. Запустить API:

```powershell
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

4. Проверить:

```powershell
curl.exe -X POST "http://localhost:8000/group" `
  -H "Content-Type: application/json" `
  -d "{\"phrases\":[\"купить айфон\",\"цена iphone\",\"ремонт стиральной машины\",\"починка стиралки\"],\"method\":\"semantic\"}"
```

Также доступны:

```text
GET http://localhost:8000/health
GET http://localhost:8000/methods
```

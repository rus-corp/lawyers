FROM python:3.11-alpine

ENV PYTHONDONTWRITEBYTECODE 1
ENV PYTHONUNBUFFERED 1

# LibreOffice and poppler draw the first page of an uploaded document for its preview.
# Liberation fonts take the place of Times New Roman and Arial with the same metrics, so lines break as in Word.
RUN apk add --no-cache libreoffice-writer poppler-utils font-liberation font-dejavu

WORKDIR /app

COPY requirements.txt .

RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

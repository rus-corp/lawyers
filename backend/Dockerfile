FROM python:3.11-alpine

ENV PYTHONDONTWRITEBYTECODE 1
ENV PYTHONUNBUFFERED 1

# LibreOffice and poppler draw the first page of an uploaded document for its preview.
# Liberation fonts take the place of Times New Roman and Arial with the same metrics, so lines break as in Word.
# The packages come from Yandex's mirror of Alpine: on the production server the default CDN failed the build.
# The list of repositories is written anew, for the image's own Alpine version.
RUN version=$(cut -d. -f1,2 /etc/alpine-release) \
 && printf 'https://mirror.yandex.ru/mirrors/alpine/v%s/main\nhttps://mirror.yandex.ru/mirrors/alpine/v%s/community\n' "$version" "$version" > /etc/apk/repositories \
 && apk add --no-cache libreoffice-writer poppler-utils font-liberation font-dejavu

WORKDIR /app

COPY requirements.txt .

RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

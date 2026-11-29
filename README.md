# Bot de Notificações no Telegram com Agrupamento e Fila Persistente

Bot em **Python** construído com `python-telegram-bot` e **SQLite** para monitorar canais, agrupar publicações feitas em sequência dentro de uma janela de tempo e enviar notificações consolidadas em um tópico específico de um grupo.

## Principais Funcionalidades

* **Agrupamento por janela de tempo:** evita múltiplas notificações seguidas quando vários itens do mesmo canal são publicados em curto intervalo, reiniciando o temporizador a cada nova mensagem.
* **Persistência em SQLite (`WAL`):** mantém fila e histórico de mensagens/itens processados, permitindo restaurar agendamentos pendentes após reinicializações.
* **Filtro de mensagens antigas:** ignora publicações anteriores ao limite de horas configurado.
* **Extração e formatação:** identifica números de capítulo/item no texto ou nome de arquivo e formata a mensagem consolidada.

## Configuração Segura

1. Copie `config.example.json` para `config.json` e preencha os IDs e itens reais (o `config.json` está listado no `.gitignore` para não ir ao repositório).
2. Defina o token do bot na variável de ambiente `TELEGRAM_BOT_TOKEN`:
   ```bash
   export TELEGRAM_BOT_TOKEN="seu_token_aqui"

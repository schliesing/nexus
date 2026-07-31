# Nexus Multimodal Ingestion

## Objetivo

Nexus deve aceitar arquivos alem de mensagens de texto/audio:

- imagens;
- PDF;
- Word;
- TXT/Markdown;
- CSV/Excel.

O sistema deve identificar o tipo, extrair o que for possivel localmente, classificar e decidir se precisa de LLM/visao antes de guardar informacao.

## Regra de armazenamento

Documento inteiro nao deve ser guardado automaticamente.

Antes de armazenar, o usuario deve escolher:

1. absorver, resumir, armazenar e classificar a informacao;
2. guardar o documento inteiro;
3. apenas classificar/visualizar sem armazenar.

No codigo atual:

- `StorageDecision.ASK_USER`;
- `StorageDecision.ABSORB_AND_CLASSIFY`;
- `StorageDecision.STORE_FULL_DOCUMENT`.

## Fluxo

```text
arquivo
-> detect_artifact
-> extract_content
-> classify_artifact
-> decide_storage
-> se precisa LLM/visao, enviar pacote estruturado ao LLM
```

## Comportamento atual

- TXT/Markdown: leitura local e classificacao textual.
- Imagem: `pillow` extrai metadata local; ainda requer LLM/visao/OCR para descricao semantica.
- PDF: `pypdf` extrai texto local de PDFs com camada de texto; PDFs escaneados ainda exigem OCR/visao.
- Word: `python-docx` extrai paragrafos de `.docx`.
- Excel: `openpyxl` extrai celulas de `.xlsx`.
- CSV: tratado como planilha via stdlib Python.

## Script

```bash
cd /Users/rafaelschliesing/Desktop/Nexus/backend
venv/bin/python scripts/run_ingestion.py /caminho/do/arquivo.pdf --decision ask
```

## Parsers instalados no projeto

- `pypdf==4.3.1`
- `python-docx==1.1.2`
- `openpyxl==3.1.5`
- `pillow==10.4.0`

Eles ficam em `backend/requirements.txt` e foram instalados no ambiente local `backend/venv`.

## Proximos conectores recomendados

- Imagens/OCR: `pytesseract`, Vision LLM ou Gemini/Minimax multimodal se disponivel.
- PDF escaneado: OCR local ou Vision LLM.

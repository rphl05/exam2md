@echo off
REM Arraste uma ou mais provas (PDF ou Word .docx) sobre este arquivo (ou sobre o atalho).
REM Gera prova.md + pasta prova_images\ ao lado de cada prova.
call "%~dp0Iniciar.bat" --converter %*

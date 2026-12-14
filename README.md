# Pix CMD Pro (v7.1)

Cobranças Pix via LofyPay **100% no terminal** — sem interface web.
O mesmo programa roda no **PC Windows (CMD)** e no **Android (Termux)**.

## Como rodar

- **Windows:** dois cliques em `INICIAR_PIX.bat`
- **Termux:** `bash iniciar_pix.sh`
- **Direto:** `python pix_cmd.py`

## Menu

```
[1] Novo pagamento          QR Code na tela + copia e cola
[2] Histórico               busca por cliente/descrição
[3] Pagamentos pendentes
[4] Saldo LofyPay           disponível, bloqueado, a receber
[5] Relatórios e exportação CSV
[6] Configurações e chaves da API
[0] Sair
```

O painel mostra recebimentos de hoje, do mês, total, pendentes e o
estado da conexão com a LofyPay.

## Reconhecimento automático sem webhook

O programa consulta o status das cobranças pendentes na LofyPay a cada
poucos segundos (respeitando o limite de 30 requisições/minuto) e avisa
na tela com som — e notificação/vibração no Termux, se o Termux:API
estiver instalado. A tela **Aguardar pagamento** mostra o tempo ao vivo.
Para isso o aparelho precisa ficar ligado e com o programa aberto.

## Produção real

1. Opção **[6] Configurações** → **[1] Adicionar chaves**.
2. Cole a **Secret Key de produção** (`sk_live_...`). Ela não aparece na
   tela, fica salva só neste aparelho (`config_local.json`) e o programa
   testa a chave na hora consultando o saldo.
3. O topo passa a mostrar **PRODUÇÃO REAL**. Gere a primeira cobrança
   com um valor pequeno para validar de ponta a ponta.

Com a chave de teste (`sk_test_...`) roda no sandbox, sem dinheiro real,
e aparece a opção de simular pagamento. Sem chave, modo demonstração.

**Nunca** envie a Secret Key por chat nem coloque no GitHub: ela dá
acesso total à conta, incluindo saques.

## Proteções

- Idempotência: se a internet cair no meio da geração, a retentativa
  devolve a mesma cobrança — nunca duplica.
- Assinatura HMAC em toda chamada (anti-replay), conforme a documentação.
- Aviso se já existir cobrança pendente igual criada há pouco.
- Confirmação antes de gerar em produção; validação de valor
  (1.234 = R$ 1.234,00; 25,50 e 25.50 = R$ 25,50), CPF/CNPJ e e-mail.
- Painel e relatórios só somam o modo atual (teste/demo não entra
  na produção), com o dia calculado no horário local; o verificador
  só consulta pendentes do modo da chave configurada.
- Histórico em SQLite com backup diário; registro em `pix_cmd.log`
  (sem chaves nem códigos copia e cola).
- Retentativas automáticas em falhas temporárias da API, respeitando
  o `Retry-After` em caso de limite de requisições.

## Limites honestos

- Se o aparelho desligar ou o programa fechar, o reconhecimento pausa
  até abrir de novo (as pendentes são retomadas ao abrir).
- O QR Code no terminal depende da fonte: se deformar, diminua a fonte
  do CMD/Termux ou use o código copia e cola.
- A pasta `segno/` desenha o QR Code (licença em `SEGNO-LICENSE.txt`).
  Não apague.

<div align="center">

<img src="docs/img/banner.svg" alt="Pix CMD Pro" width="100%">

# Pix CMD Pro

**Sistema de cobranças Pix via [LofyPay](https://docs.lofypay.com), rodando 100% no terminal.**

Gere cobranças com QR Code, envie o código copia e cola, reconheça pagamentos
automaticamente e acompanhe saldo e histórico — sem interface web, sem servidor
e sem webhook. O mesmo programa roda no **PC Windows (CMD)** e no
**Android (Termux)**.

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-CMD-0078D6?logo=windows&logoColor=white)
![Android](https://img.shields.io/badge/Android-Termux-3DDC84?logo=android&logoColor=white)
![Pix](https://img.shields.io/badge/Pix-LofyPay-00BDAE)
![Versão](https://img.shields.io/badge/vers%C3%A3o-7.1-4ade80)

</div>

> [!WARNING]
> Com a chave de produção (`sk_live_`), as cobranças movimentam **dinheiro real**.
> Valide a primeira cobrança com um valor pequeno antes de usar com clientes.
> **Nunca** envie sua Secret Key por chat, e-mail ou repositório: ela dá acesso
> total à conta, incluindo saques.

---

## 📸 Como é o programa

<img src="docs/img/painel.svg" alt="Painel principal do Pix CMD Pro" width="820">

O painel mostra, logo ao abrir: quanto entrou **hoje**, **no mês** e no
**total**, quantas cobranças estão **pendentes**, se a **conexão com a
LofyPay** está ativa e o horário da **última verificação automática**.

### Cobrança gerada

<img src="docs/img/cobranca.svg" alt="Cobrança Pix com QR Code no terminal" width="820">

Ao gerar, o **QR Code é desenhado na própria tela do terminal** para o cliente
escanear, e o **código copia e cola** já sai copiado para a área de
transferência. Dá para enviar pelo **WhatsApp** direto do menu ou abrir a tela
**Aguardar pagamento**, que atualiza ao vivo até o Pix cair.

### Histórico e saldo

<img src="docs/img/historico.svg" alt="Histórico de pagamentos" width="820">

<img src="docs/img/saldo.svg" alt="Saldo da conta LofyPay" width="820">

*Imagens com dados de exemplo, geradas a partir das telas reais do programa.
Nenhum código exibido é pagável.*

---

## ✨ Funções

| Função | O que faz |
| --- | --- |
| 💸 **Novo pagamento** | Valor, cliente, CPF/CNPJ, e-mail e descrição opcionais; QR Code + copia e cola |
| 🔔 **Reconhecimento automático** | Consulta o status na LofyPay a cada poucos segundos, **sem webhook**, e avisa com som (e notificação/vibração no Termux) |
| 🧾 **Histórico** | Últimas cobranças, busca por cliente/descrição e reabertura de qualquer cobrança |
| ⏳ **Pendentes** | Cobranças aguardando, com tempo restante de validade |
| 🏦 **Saldo LofyPay** | Disponível, bloqueado e a receber, direto da API |
| 📊 **Relatórios** | Hoje, mês, total, ticket médio, contagem por status e **exportação CSV** |
| ⚙️ **Configurações** | Chaves da API, validade da cobrança e som — tudo pelo menu |
| 🧪 **Sandbox** | Com chave de teste (`sk_test_`), simula pagamentos sem dinheiro real |

### Proteções contra erro

- **Idempotência:** se a internet cair no meio da geração, a retentativa
  devolve a *mesma* cobrança — nunca duplica.
- **Assinatura HMAC** em toda chamada à API (anti-replay), conforme a
  documentação da LofyPay.
- **Rate limit respeitado:** as consultas ficam abaixo do limite de
  30 requisições/minuto por IP, e o programa obedece ao `Retry-After`.
- **Aviso de duplicidade** se já existir cobrança pendente igual criada há pouco.
- **Confirmação antes de gerar** em produção e validação de valor
  (`25,50`, `25.50` e `1.234` são interpretados corretamente), CPF/CNPJ e e-mail.
- **Backup diário** do histórico e registro em `pix_cmd.log`
  (sem chaves nem códigos copia e cola).

---

## 🚀 Instalação

Pré-requisito: **Python 3.9 ou mais novo**. Nenhuma biblioteca precisa ser
instalada — a que desenha o QR Code (`segno/`) já vem na pasta.

### Android (Termux)

```bash
pkg update && pkg install -y git python
git clone https://github.com/cortzygamer26/pix-cmd-pro.git
cd pix-cmd-pro
bash iniciar_pix.sh
```

> [!TIP]
> Tire o Termux da otimização de bateria do Android, para o sistema não
> encerrar o programa em segundo plano. O atalho já liga o *wake-lock*.

### Windows

```bat
git clone https://github.com/cortzygamer26/pix-cmd-pro.git
```

Depois, dentro da pasta, dê **dois cliques em `INICIAR_PIX.bat`**.
Se o Python ainda não estiver instalado, o atalho avisa e indica o download
(marque *"Add python.exe to PATH"* na instalação).

### Atualizar

```bash
git pull
```

Sua chave e seu histórico ficam em arquivos locais ignorados pelo Git,
então atualizar **não apaga nada**.

---

## 🔑 Configurando a LofyPay

Na primeira abertura, o programa oferece a configuração. Depois, fica na
opção **[6] Configurações e chaves da API**.

1. No painel da LofyPay, gere a **Secret Key**:
   - `sk_live_...` → **produção real** (dinheiro de verdade)
   - `sk_test_...` → **sandbox** (testes, sem dinheiro real)
2. Cole no programa. A chave **não aparece na tela**, fica salva só no seu
   aparelho (`config_local.json`) e é **testada na hora** consultando o saldo.
3. O topo do painel passa a mostrar o modo ativo: **PRODUÇÃO REAL**,
   **SANDBOX** ou **DEMONSTRAÇÃO** (sem chave, cobranças falsas).

A **Public Key** (`pk_...`) é opcional: o Pix não a utiliza, ela fica apenas
guardada para usos futuros (ex.: cartão). Se você colar a chave no campo
errado, o programa avisa.

---

## 🔄 Como o reconhecimento automático funciona (sem webhook)

```mermaid
sequenceDiagram
    participant Voce as Você (terminal)
    participant Pix as Pix CMD Pro
    participant Lofy as API LofyPay
    participant Cliente
    Voce->>Pix: gera cobrança (valor, cliente)
    Pix->>Lofy: POST /api/v1/gateway
    Lofy-->>Pix: QR Code + copia e cola
    Pix-->>Cliente: QR Code na tela / WhatsApp
    Cliente->>Lofy: paga o Pix no banco
    loop a cada poucos segundos
        Pix->>Lofy: POST /api/v1/status
        Lofy-->>Pix: WAITING_FOR_APPROVAL → PAID_OUT
    end
    Pix-->>Voce: 🔔 "R$ 85,00 de Maria Silva: PAGO"
```

Como o programa roda no seu aparelho, ele **precisa ficar aberto** para
reconhecer os pagamentos. Se fechar, nada se perde: ao abrir de novo, as
cobranças pendentes voltam a ser verificadas.

---

## 🗂️ Estrutura do projeto

```text
pix-cmd/
├── pix_cmd.py          # o programa inteiro (menu, API, banco, QR Code)
├── INICIAR_PIX.bat     # atalho de dois cliques no Windows
├── iniciar_pix.sh      # atalho no Android (Termux, com wake-lock)
├── segno/              # biblioteca que desenha o QR Code (ver SEGNO-LICENSE.txt)
├── docs/img/           # imagens deste README
└── README.md
```

Arquivos criados **no seu aparelho** ao usar (nunca vão para o GitHub):

| Arquivo | Conteúdo |
| --- | --- |
| `config_local.json` | Suas chaves da API e preferências |
| `pix_local.db` | Histórico de cobranças (SQLite) |
| `pix_local-backup-*.db` | Backup diário do histórico (últimos 7) |
| `pix_cmd.log` | Registro de eventos e erros |
| `historico-pix-*.csv` | Exportações do menu de relatórios |

---

## 🛠️ Problemas comuns

<details>
<summary><b>O QR Code ficou deformado na tela</b></summary>

Diminua o tamanho da fonte do CMD/Termux (Ctrl + `-` no Windows, gesto de
pinça no Termux) ou use o código copia e cola, que funciona sempre.
</details>

<details>
<summary><b>"Chave não encontrada" ou "chave inválida"</b></summary>

Confira se copiou a **Secret Key** inteira (`sk_live_` ou `sk_test_`), sem
espaços. Public Key (`pk_`) não serve para o Pix. Use a opção
**[6] → [2] Testar conexão e chave** para validar.
</details>

<details>
<summary><b>O pagamento não foi reconhecido</b></summary>

Confirme que o programa ficou aberto e com internet: o painel mostra
"LofyPay: online" e o horário da última verificação. Cobranças expiradas
não podem mais ser pagas — gere uma nova.
</details>

<details>
<summary><b>O Termux fecha sozinho</b></summary>

Desative a otimização de bateria para o Termux nas configurações do Android.
O atalho `iniciar_pix.sh` já ativa o wake-lock ao iniciar.
</details>

---

## 🧭 Próximos passos

- [ ] Validação da primeira cobrança real
- [ ] Impressão de comprovante
- [ ] Acesso fora de casa (nuvem + webhook) como evolução futura

## 📄 Licença

Uso pessoal do autor. A biblioteca `segno/` mantém a própria licença
(ver `SEGNO-LICENSE.txt`). Integração conforme a
[documentação oficial da LofyPay](https://docs.lofypay.com).

<div align="center">

Feito para vender sem complicação: **abriu o terminal, gerou, recebeu.** 💸

</div>

<#
.SYNOPSIS
  회사 PC 사전 점검: 웹앱(리서치 데스크)을 옮기기 전에, 이 PC와 회사 네트워크가 무엇을 허용하고
  무엇을 막는지 한 표로 보여 준다. 아무것도 설치하지 않고, 비밀 값(키·비밀번호)도 묻지 않는다.

.DESCRIPTION
  이 PC에서 다음을 차례로 확인한다.
    1. PC 환경: PowerShell 버전과 제한 모드, 스크립트 실행 정책, 윈도우 버전, 관리자 여부,
       시스템 드라이브 남은 공간, 긴 경로 허용, git / python(3.11 이상 필요) / node / npm / docker.
       프로그램이 없는 것은 "정보"로만 적는다(실패가 아님).
    2. 프록시 설정: HTTP_PROXY / HTTPS_PROXY / NO_PROXY 환경 변수, 윈도우 시스템 프록시, WinHTTP 프록시.
       프록시 주소에 로그인 정보가 들어 있어도 호스트:포트만 보여 준다.
    3. HTTPS(443) 접속: GitHub, PyPI, npm, Supabase, Cloudflare R2, Anthropic, OpenAI, 텔레그램 웹 API.
       주소 찾기(DNS) -> 연결(TCP 443) -> 암호화 연결(TLS) -> 인증서 발급자 순서로 본다. 발급자가 흔한
       공인 인증기관 이름이 아니면 회사 보안 장비가 암호화를 풀어 보는 것("가로채기")으로 의심한다(힌트일 뿐
       확정은 아님). 프록시가 설정돼 있으면 프록시를 거친 접속도 해 본다(HTTP 상태 코드가 무엇이든
       돌아오면 대상까지 닿은 것).
    4. 직접 연결: Supabase DB 풀러 5432·6543(PostgreSQL), 텔레그램 서버 3곳(443). 연결된 뒤 그 서버가
       실제로 대답하는지도 본다(PostgreSQL은 암호화 요청에 대한 1바이트 응답, 텔레그램은 첫 인사 응답).
       로그인은 하지 않는다.
  표 아래 "무엇을 뜻하나"에는 해당하는 줄만 쉬운 말로 적는다.

  판정: 정상 / 막힘 / 가로채기 의심 / 건너뜀(값을 안 줘서 안 봄) / 정보(좋고 나쁨이 없는 사실).

  PowerShell이 회사 정책으로 제한 모드(ConstrainedLanguage)면 .NET 연결 기능을 쓸 수 없어서, HTTPS는
  Invoke-WebRequest로 닿는지만 보고(인증서 발급자 확인 생략), 직접 연결은 Test-NetConnection으로 본다.

  쓰는 것: -OutFile을 준 경우 그 파일 하나(UTF-8). 그 밖에는 아무것도 쓰지 않고 설치하지 않는다.
  보내는 것: 위 주소들로의 연결 시도와 짧은 요청뿐이다. 계정·키·비밀번호를 쓰지 않는다.

  걸리는 시간: 보통 1분 안. 다 막힌 네트워크에서는 대상마다 -TimeoutSec 몇 배씩 기다려 몇 분 걸릴 수 있다.

  종료 코드:
    0 = 점검을 끝까지 마침. 막힌 곳이 있어도 0이다(합격·불합격 검사가 아니라 조사다).
    1 = 스크립트 자체 오류로 중간에 멈춤, 또는 -OutFile에 저장하지 못함.

.PARAMETER SupabaseRef
  Supabase 프로젝트 ID(20자 안팎의 영문 소문자·숫자). <ID>.supabase.co 로 HTTPS 접속을 본다.
  https://<ID>.supabase.co 형태로 줘도 된다. 비우면 그 줄은 "건너뜀".

.PARAMETER PoolerHost
  Supabase DB 풀러 주소(예: aws-0-ap-northeast-2.pooler.supabase.com). 5432와 6543 포트를 본다.
  비우면 두 줄은 "건너뜀".

.PARAMETER R2Endpoint
  Cloudflare R2 주소(https://<계정ID>.r2.cloudflarestorage.com). 비우면 그 줄은 "건너뜀".

.PARAMETER OutFile
  결과를 이 파일에도 저장한다(UTF-8, 메모장으로 열림). 비우면 화면에만 보여 준다.

.PARAMETER TimeoutSec
  대상 하나의 단계(DNS·연결·TLS·프록시 요청)마다 기다리는 최대 초. 기본 8초(1~120).

.PARAMETER Proxy
  IT가 알려 준 프록시(호스트:포트)로도 확인하고 싶을 때. 주면 모든 HTTPS 대상을 이 프록시 경유로도
  요청해 본다. 로그인 정보는 넣지 않는다(넣어도 버린다). 윈도우 로그인 계정 인증은 자동으로 쓴다.

.PARAMETER ExtraHttps
  추가로 볼 HTTPS 주소(호스트 또는 호스트:포트, 쉼표로 여러 개). 예: 사내 패키지 저장소.

.PARAMETER ExtraTcp
  추가로 볼 직접 연결 주소(호스트:포트, 쉼표로 여러 개). 예: 사내 DB, 막힘 판정 시험용 닫힌 포트.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File check-network.ps1

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File check-network.ps1 -SupabaseRef abcdefghijklmnopqrst -PoolerHost aws-0-ap-northeast-2.pooler.supabase.com -R2Endpoint https://<계정ID>.r2.cloudflarestorage.com -OutFile .\network-report.txt
#>
[CmdletBinding()]
param(
    [string]$SupabaseRef = "",
    [string]$PoolerHost = "",
    [string]$R2Endpoint = "",
    [string]$OutFile = "",
    [ValidateRange(1, 120)]
    [int]$TimeoutSec = 8,
    [string]$Proxy = "",
    [string[]]$ExtraHttps = @(),
    [string[]]$ExtraTcp = @()
)

# PS 5.1 wraps a native exe's stderr as ErrorRecord; with Stop that would abort
# the survey. Every check handles its own failure instead.
$ErrorActionPreference = "Continue"

$script:FullLanguage = ($ExecutionContext.SessionState.LanguageMode -eq "FullLanguage")
$script:TimeoutMs = $TimeoutSec * 1000
$script:Rows = @()
$script:ReportLines = @()
$script:SystemProxy = $null
$script:ExplicitProxy = $null
$script:ExplicitProxyText = ""
$script:EnvProxy = $null
$script:EnvProxyText = ""
$script:PacHost = ""
$script:TlsSeen = @{ Errors = ""; Root = "" }

$SecPc = "PC 환경"
$SecProxy = "프록시 설정"
$SecHttps = "HTTPS 접속 (443)"
$SecTcp = "직접 연결 (DB, 텔레그램)"

# Words found in the issuer name of certificates from well-known public CAs.
# A certificate whose issuer has none of them is likely re-signed by a
# corporate TLS-inspection device. A hint, not a proof.
$PublicIssuerWords = @(
    "Let's Encrypt", "ISRG", "Google Trust Services", "DigiCert", "GeoTrust", "Thawte", "RapidSSL",
    "Amazon", "Sectigo", "Comodo", "USERTrust", "GlobalSign", "Microsoft", "Cloudflare",
    "GoDaddy", "Go Daddy", "Starfield", "Entrust", "Baltimore", "SSL.com", "SSL Corp", "IdenTrust"
)
# Vendors of TLS-inspection devices and antivirus products that re-sign traffic.
$InspectorWords = @(
    "Zscaler", "Fortinet", "FortiGate", "Palo Alto", "Netskope", "Blue Coat", "Forcepoint", "Sophos",
    "Kaspersky", "Avast", "ESET", "Bitdefender", "Trend Micro", "McAfee", "Cisco", "Check Point",
    "WatchGuard", "SonicWall", "Menlo", "AhnLab", "SECUI", "Somansa", "Genian"
)

# ---------------------------------------------------------------- output helpers

function Add-Row {
    param(
        [string]$Sec,
        [string]$Key,
        [string]$Name,
        [string]$Verdict,
        [string]$Detail,
        [hashtable]$Flags = @{}
    )
    $script:Rows += @{ Sec = $Sec; Key = $Key; Name = $Name; Verdict = $Verdict; Detail = $Detail; Flags = $Flags }
}

function Get-CellWidth {
    # Console cells a string takes: Hangul and other East Asian wide letters take two.
    param([string]$Text)
    $w = 0
    foreach ($ch in $Text.ToCharArray()) {
        $c = [int]$ch
        if (($c -ge 0x1100 -and $c -le 0x115F) -or ($c -ge 0x2E80 -and $c -le 0xA4CF) -or
            ($c -ge 0xAC00 -and $c -le 0xD7A3) -or ($c -ge 0xF900 -and $c -le 0xFAFF) -or
            ($c -ge 0xFE30 -and $c -le 0xFE4F) -or ($c -ge 0xFF00 -and $c -le 0xFF60) -or
            ($c -ge 0xFFE0 -and $c -le 0xFFE6)) {
            $w += 2
        } else {
            $w += 1
        }
    }
    return $w
}

function Format-Cell {
    param([string]$Text, [int]$Width)
    $pad = $Width - (Get-CellWidth $Text)
    if ($pad -lt 0) { $pad = 0 }
    return ($Text + (" " * $pad))
}

function Split-ByWidth {
    # Wrap text into lines of at most $Width cells, breaking at spaces when possible.
    param([string]$Text, [int]$Width)
    $lines = @()
    $current = ""
    foreach ($word in ($Text -split " ")) {
        if ($word -eq "") { continue }
        if ($current) { $candidate = $current + " " + $word } else { $candidate = $word }
        if ((Get-CellWidth $candidate) -le $Width) {
            $current = $candidate
            continue
        }
        if ($current) {
            $lines += $current
            $current = ""
        }
        while ((Get-CellWidth $word) -gt $Width) {
            $take = ""
            $i = 0
            while ($i -lt $word.Length -and (Get-CellWidth ($take + $word[$i])) -le $Width) {
                $take += $word[$i]
                $i++
            }
            if ($i -eq 0) { $take = [string]$word[0]; $i = 1 }
            $lines += $take
            $word = $word.Substring($i)
        }
        $current = $word
    }
    if ($current) { $lines += $current }
    if ($lines.Count -eq 0) { $lines = @("") }
    return $lines
}

function Write-Line {
    param([string]$Text, [string]$Color = "")
    $script:ReportLines += $Text
    if ($Color) { Write-Host $Text -ForegroundColor $Color } else { Write-Host $Text }
}

function Get-VerdictColor {
    param([string]$Verdict)
    switch ($Verdict) {
        "정상" { return "Green" }
        "막힘" { return "Red" }
        "가로채기 의심" { return "Yellow" }
        "건너뜀" { return "DarkGray" }
        default { return "Cyan" }
    }
}

function Write-Progress-Line {
    # Console only; not part of the saved report.
    param([string]$Text)
    Write-Host ("  " + $Text) -ForegroundColor DarkGray
}

# ---------------------------------------------------------------- text helpers

function Get-SafeProxyText {
    # host:port of a proxy setting, never the login part of a URL.
    # Handles "http://user:pass@host:port/", "host:port" and "http=h:p;https=h:p".
    param([string]$Value)
    $out = @()
    $hadCredential = $false
    foreach ($piece in ($Value -split ";")) {
        $p = $piece.Trim()
        if (-not $p) { continue }
        $label = ""
        if ($p -match "^([A-Za-z]+)=(.*)$") {
            $label = $Matches[1] + "="
            $p = $Matches[2]
        }
        $p = $p -replace "^[A-Za-z][A-Za-z0-9+.\-]*://", ""
        $at = $p.LastIndexOf("@")
        if ($at -ge 0) {
            $p = $p.Substring($at + 1)
            $hadCredential = $true
        }
        $slash = $p.IndexOf("/")
        if ($slash -ge 0) { $p = $p.Substring(0, $slash) }
        if ($p) { $out += ($label + $p) }
    }
    return @{ Text = ($out -join "; "); HadCredential = $hadCredential }
}

function Get-UrlHost {
    # Host part of a URL or "host[:port]" text, without login or path.
    param([string]$Value)
    $v = ([string]$Value).Trim()
    $v = $v -replace "^[A-Za-z][A-Za-z0-9+.\-]*://", ""
    $at = $v.LastIndexOf("@")
    if ($at -ge 0) { $v = $v.Substring($at + 1) }
    $cut = $v.IndexOfAny([char[]]@("/", "?", "#"))
    if ($cut -ge 0) { $v = $v.Substring(0, $cut) }
    return $v
}

function Split-HostPort {
    # "host", "host:port" or "[v6]:port" -> @{ Host; Port } (Port 0 when not given, -1 when invalid)
    param([string]$Value)
    $v = Get-UrlHost $Value
    if ($v -match "^\[([^\]]+)\](?::(\d+))?$") {
        $h = $Matches[1]
        $portText = $Matches[2]
    } elseif ($v -match "^([^:]+):(\d+)$") {
        $h = $Matches[1]
        $portText = $Matches[2]
    } elseif ($v -match "^[^:]+$") {
        $h = $v
        $portText = ""
    } else {
        return @{ Host = $v; Port = -1 }
    }
    $port = 0
    if ($portText) {
        $port = [int]$portText
        if ($port -lt 1 -or $port -gt 65535) { $port = -1 }
    }
    return @{ Host = $h; Port = $port }
}

function Get-IssuerName {
    # Organisation (O=) of a certificate issuer name, else its common name (CN=).
    param([string]$DistinguishedName)
    if ($DistinguishedName -match '(?:^|,\s*)O=("[^"]*"|[^,]*)') { return $Matches[1].Trim('"', ' ') }
    if ($DistinguishedName -match '(?:^|,\s*)CN=("[^"]*"|[^,]*)') { return $Matches[1].Trim('"', ' ') }
    return $DistinguishedName
}

function Get-DnNames {
    # Only the name parts (CN, OU, O) of a certificate name: the place parts
    # (L=San Francisco ...) must not match a vendor word such as "Cisco".
    param([string]$DistinguishedName)
    $names = @()
    foreach ($m in [regex]::Matches([string]$DistinguishedName, '(?:^|,\s*)(?:CN|OU|O)=("[^"]*"|[^,]*)')) {
        $names += $m.Groups[1].Value.Trim('"', ' ')
    }
    return ($names -join " | ")
}

function Test-WordIn {
    # First word of $Words found as a whole word in the name parts of $DistinguishedName, or "".
    param([string]$DistinguishedName, [string[]]$Words)
    $text = Get-DnNames $DistinguishedName
    foreach ($w in $Words) {
        if ($text -match ("(?<![A-Za-z0-9])" + [regex]::Escape($w) + "(?![A-Za-z0-9])")) { return $w }
    }
    return ""
}

function Test-PrivateAddress {
    # True for addresses a public service name should never resolve to
    # (block pages and sinkholes of a company DNS often use them).
    param([string]$Ip)
    if ($Ip -match "^(\d+)\.(\d+)\.\d+\.\d+$") {
        $a = [int]$Matches[1]
        $b = [int]$Matches[2]
        if ($a -eq 0 -or $a -eq 10 -or $a -eq 127) { return $true }
        if ($a -eq 169 -and $b -eq 254) { return $true }
        if ($a -eq 172 -and $b -ge 16 -and $b -le 31) { return $true }
        if ($a -eq 192 -and $b -eq 168) { return $true }
        if ($a -eq 100 -and $b -ge 64 -and $b -le 127) { return $true }
        return $false
    }
    if ($Ip -eq "::1" -or $Ip -eq "::" -or $Ip -match "^(fc|fd|fe80)") { return $true }
    return $false
}

function Get-ShortText {
    param([string]$Text, [int]$Max = 80)
    $t = ([string]$Text -replace "\s+", " ").Trim()
    if ($t.Length -gt $Max) { $t = $t.Substring(0, $Max) + "..." }
    return $t
}

# ---------------------------------------------------------------- network primitives (full language mode)

function Resolve-HostAddress {
    param([string]$HostName)
    $r = @{ Ok = $false; Address = $null; Text = ""; Error = "" }
    try {
        $ar = [System.Net.Dns]::BeginGetHostAddresses($HostName, $null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne($script:TimeoutMs)) {
            $r.Error = "DNS 응답 시간 초과(주소를 못 찾음)"
            return $r
        }
        $all = @([System.Net.Dns]::EndGetHostAddresses($ar))
        $v4 = @($all | Where-Object { $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork })
        if ($v4.Count -gt 0) {
            $r.Address = $v4[0]
        } elseif ($all.Count -gt 0) {
            $r.Address = $all[0]
        }
        if ($null -eq $r.Address) {
            $r.Error = "DNS에서 주소를 못 찾음"
            return $r
        }
        $r.Ok = $true
        $r.Text = $r.Address.ToString()
    } catch {
        $r.Error = "DNS에서 주소를 못 찾음"
    }
    return $r
}

function Get-SocketErrorText {
    param($Exception)
    $e = $Exception
    while ($e) {
        if ($e -is [System.Net.Sockets.SocketException]) {
            $code = [string]$e.SocketErrorCode
            if ($code -eq "ConnectionRefused") { return "연결 거부(그 포트가 닫혀 있거나 장비가 거절)" }
            if ($code -eq "TimedOut") { return "응답 시간 초과(방화벽이 조용히 막는 모양)" }
            if ($code -eq "HostUnreachable" -or $code -eq "NetworkUnreachable") { return "가는 길이 없음(네트워크에서 막힘)" }
            if ($code -eq "AccessDenied") { return "이 PC의 보안 프로그램이 연결을 막음" }
            if ($code -eq "ConnectionReset" -or $code -eq "ConnectionAborted") { return "연결이 끊김(보안 장비가 끊은 모양)" }
            return "연결 실패(" + $code + ")"
        }
        $e = $e.InnerException
    }
    return "연결 실패(" + (Get-ShortText $Exception.Message 60) + ")"
}

function Connect-Tcp {
    param($Address, [int]$Port)
    $r = @{ Ok = $false; Client = $null; Error = "" }
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient($Address.AddressFamily)
        $ar = $client.BeginConnect($Address, $Port, $null, $null)
        if (-not $ar.AsyncWaitHandle.WaitOne($script:TimeoutMs)) {
            $client.Close()
            $r.Error = "연결 시간 초과(방화벽이 조용히 막는 모양)"
            return $r
        }
        $client.EndConnect($ar)
        $client.ReceiveTimeout = $script:TimeoutMs
        $client.SendTimeout = $script:TimeoutMs
        $r.Ok = $true
        $r.Client = $client
    } catch {
        if ($client) { $client.Close() }
        $r.Error = Get-SocketErrorText $_.Exception
    }
    return $r
}

function Get-TlsErrorText {
    param($Exception)
    $e = $Exception
    while ($e) {
        if ($e -is [System.Net.Sockets.SocketException]) {
            $code = [string]$e.SocketErrorCode
            if ($code -eq "TimedOut") { return "암호화 연결(TLS) 응답 시간 초과(보안 장비가 붙잡는 모양)" }
            if ($code -eq "ConnectionReset" -or $code -eq "ConnectionAborted") { return "암호화 연결(TLS) 중 끊김(사이트 이름을 보고 막는 모양)" }
            return "암호화 연결(TLS) 실패(" + $code + ")"
        }
        if ($e -is [System.Security.Authentication.AuthenticationException]) { return "암호화 연결(TLS) 실패(서버가 거절)" }
        if ($e -is [System.IO.IOException] -and -not $e.InnerException) { return "암호화 연결(TLS) 중 끊김(사이트 이름을 보고 막는 모양)" }
        $e = $e.InnerException
    }
    return "암호화 연결(TLS) 실패(" + (Get-ShortText $Exception.Message 60) + ")"
}

function Test-TlsHandshake {
    # TLS 1.2 handshake with SNI. Accepts any certificate, but records whether
    # Windows would have trusted it and who issued it.
    param($Client, [string]$HostName)
    $r = @{ Ok = $false; Issuer = ""; Root = ""; PolicyErrors = ""; Protocol = ""; Error = "" }
    $script:TlsSeen = @{ Errors = ""; Root = "" }
    $ssl = $null
    try {
        # Runs synchronously on this thread inside AuthenticateAsClient.
        $callback = [System.Net.Security.RemoteCertificateValidationCallback] {
            param($s, $certificate, $chain, $sslPolicyErrors)
            $script:TlsSeen.Errors = [string]$sslPolicyErrors
            try {
                if ($chain -and $chain.ChainElements.Count -gt 0) {
                    $script:TlsSeen.Root = $chain.ChainElements[$chain.ChainElements.Count - 1].Certificate.Subject
                }
            } catch { }
            return $true
        }
        $ssl = New-Object System.Net.Security.SslStream($Client.GetStream(), $false, $callback)
        $ssl.AuthenticateAsClient($HostName, $null, [System.Security.Authentication.SslProtocols]::Tls12, $false)
        $r.Ok = $true
        if ($ssl.RemoteCertificate) { $r.Issuer = [string]$ssl.RemoteCertificate.Issuer }
        $r.Root = [string]$script:TlsSeen.Root
        $r.PolicyErrors = [string]$script:TlsSeen.Errors
        $r.Protocol = [string]$ssl.SslProtocol
    } catch {
        $r.Error = Get-TlsErrorText $_.Exception
    } finally {
        if ($ssl) { try { $ssl.Dispose() } catch { } }
    }
    return $r
}

function Get-WebErrorText {
    param([string]$Status)
    switch ($Status) {
        "NameResolutionFailure" { return "DNS에서 주소를 못 찾음" }
        "ProxyNameResolutionFailure" { return "프록시 주소를 DNS에서 못 찾음" }
        "ConnectFailure" { return "연결 실패" }
        "Timeout" { return "응답 시간 초과" }
        "TrustFailure" { return "인증서를 윈도우가 신뢰하지 않음" }
        "SecureChannelFailure" { return "암호화 연결(TLS) 실패" }
        "ConnectionClosed" { return "연결이 끊김" }
        "ReceiveFailure" { return "연결이 끊김" }
        "SendFailure" { return "연결이 끊김" }
        default { return "요청 실패(" + $Status + ")" }
    }
}

function Get-ProxyForUrl {
    # Which proxy applies to this URL: -Proxy, then the Windows system proxy
    # (PAC included), then HTTPS_PROXY. $null when the URL goes out directly.
    param([string]$Url)
    if ($script:ExplicitProxy) {
        return @{ Proxy = $script:ExplicitProxy; Text = $script:ExplicitProxyText; Source = "-Proxy" }
    }
    if ($script:SystemProxy) {
        try {
            $u = New-Object System.Uri($Url)
            $p = $script:SystemProxy.GetProxy($u)
            if ($p -and $p.AbsoluteUri -ne $u.AbsoluteUri) {
                return @{ Proxy = $script:SystemProxy; Text = ($p.Host + ":" + $p.Port); Source = "시스템 프록시" }
            }
        } catch { }
    }
    if ($script:EnvProxy) {
        return @{ Proxy = $script:EnvProxy; Text = $script:EnvProxyText; Source = "HTTPS_PROXY" }
    }
    return $null
}

function Invoke-ProxyGet {
    # HTTPS GET through a proxy. Any HTTP status from the target counts as
    # reached. A status without a TLS certificate came from the proxy itself
    # (for example a refused CONNECT), so it does not count.
    param([string]$Url, $ProxyObject)
    $r = @{ Reached = $false; Status = 0; Issuer = ""; TrustFailure = $false; AuthRequired = $false; Error = "" }
    $req = $null
    $resp = $null
    try {
        $req = [System.Net.WebRequest]::Create($Url)
        $req.Method = "GET"
        $req.Timeout = $script:TimeoutMs
        $req.ReadWriteTimeout = $script:TimeoutMs
        $req.AllowAutoRedirect = $false
        $req.UserAgent = "check-network/1.0"
        $req.Proxy = $ProxyObject
        $resp = $req.GetResponse()
        $r.Status = [int]$resp.StatusCode
    } catch {
        $e = $_.Exception
        while ($e -and -not ($e -is [System.Net.WebException])) { $e = $e.InnerException }
        if ($e -and $e.Response) {
            try { $r.Status = [int]$e.Response.StatusCode } catch { $r.Status = 0 }
            try { $e.Response.Close() } catch { }
            if ($r.Status -eq 0) { $r.Error = "프록시 응답을 읽지 못함" }
        } elseif ($e) {
            $st = [string]$e.Status
            if ($st -eq "TrustFailure") { $r.TrustFailure = $true }
            $r.Error = Get-WebErrorText $st
        } else {
            $r.Error = "요청 실패(" + (Get-ShortText $_.Exception.Message 60) + ")"
        }
    } finally {
        if ($resp) { try { $resp.Close() } catch { } }
    }
    try {
        if ($req -and $req.ServicePoint -and $req.ServicePoint.Certificate) {
            $r.Issuer = [string]$req.ServicePoint.Certificate.Issuer
        }
    } catch { }
    if ($r.Status -eq 407) {
        $r.AuthRequired = $true
        $r.Error = "프록시가 로그인(인증)을 요구함(HTTP 407)"
    } elseif ($r.Status -gt 0 -and $r.Issuer) {
        $r.Reached = $true
    } elseif ($r.Status -gt 0) {
        $r.Error = "프록시가 거절함(HTTP " + $r.Status + ")"
    }
    return $r
}

function Get-ProbeReply {
    # Sends $Bytes on a connected socket and reads until $MinBytes arrived, the
    # peer closed, or the timeout passed. Returns @{ Count; Bytes } (Count 0 = no reply).
    param($Client, [byte[]]$Bytes, [int]$MinBytes = 1)
    $buf = New-Object byte[] 256
    $total = 0
    try {
        $stream = $Client.GetStream()
        $stream.Write($Bytes, 0, $Bytes.Length)
        while ($total -lt $MinBytes) {
            $n = $stream.Read($buf, $total, $buf.Length - $total)
            if ($n -le 0) { break }
            $total += $n
        }
    } catch { }
    return @{ Count = $total; Bytes = $buf }
}

function Test-TelegramReply {
    # A Telegram server answers req_pq_multi with resPQ: abridged length byte,
    # auth_key_id 0 (8 zero bytes), message_id, length, constructor 0x05162463
    # at offset 21. A transport error is length 1 + a negative 32-bit code.
    # Anything else (a TLS alert, an HTTP page) came from some other device.
    param($Reply)
    $b = $Reply.Bytes
    if ($Reply.Count -ge 5 -and $b[0] -eq 1 -and $b[4] -ge 128) { return $true }
    if ($Reply.Count -lt 25) { return $false }
    for ($i = 1; $i -le 8; $i++) { if ($b[$i] -ne 0) { return $false } }
    return ($b[21] -eq 0x63 -and $b[22] -eq 0x24 -and $b[23] -eq 0x16 -and $b[24] -eq 0x05)
}

function New-PostgresProbe {
    # PostgreSQL SSLRequest: length 8 + code 80877103. A server answers one byte, S or N.
    return , ([byte[]](0, 0, 0, 8, 4, 210, 22, 47))
}

function New-TelegramProbe {
    # MTProto abridged transport (0xEF), then one unencrypted req_pq_multi:
    # auth_key_id 0, message_id = unix time * 2^32, length 20,
    # constructor 0xbe7e8ef1, 16-byte random nonce. A Telegram server answers resPQ.
    $b = New-Object byte[] 42
    $b[0] = 0xEF
    $b[1] = 10
    $msgId = [long]([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) * 4294967296
    [Array]::Copy([BitConverter]::GetBytes([long]$msgId), 0, $b, 10, 8)
    [Array]::Copy([BitConverter]::GetBytes([int]20), 0, $b, 18, 4)
    [Array]::Copy([BitConverter]::GetBytes([uint32]3195965169), 0, $b, 22, 4)
    $nonce = New-Object byte[] 16
    (New-Object System.Random).NextBytes($nonce)
    [Array]::Copy($nonce, 0, $b, 26, 16)
    return , $b
}

# ---------------------------------------------------------------- PC checks

function Invoke-Quietly {
    # Runs "<path> <arguments>" and returns stdout+stderr text ("" on failure or timeout).
    param([string]$Path, [string]$Arguments, [int]$TimeoutMs = 20000)
    if (-not $script:FullLanguage) {
        try { return ((& $Path ($Arguments -split " ") 2>&1 | Out-String).Trim()) } catch { return "" }
    }
    $p = $null
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $Path
        $psi.Arguments = $Arguments
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.CreateNoWindow = $true
        $p = [System.Diagnostics.Process]::Start($psi)
        $o = $p.StandardOutput.ReadToEndAsync()
        $e = $p.StandardError.ReadToEndAsync()
        if (-not $p.WaitForExit($TimeoutMs)) {
            try { $p.Kill() } catch { }
            return ""
        }
        return ([string]$o.Result + "`n" + [string]$e.Result).Trim()
    } catch {
        return ""
    } finally {
        if ($p) { try { $p.Dispose() } catch { } }
    }
}

function Find-Tool {
    param([string]$Name)
    $found = @(Get-Command -Name $Name -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -match "^\.(exe|cmd|bat|com)$" })
    if ($found.Count -eq 0) { return $null }
    return $found[0]
}

function Add-ToolRow {
    param([string]$Name)
    $sec = $SecPc
    $tool = Find-Tool $Name
    if (-not $tool) {
        $flags = @{}
        $flags["Missing"] = $true
        $detail = "없음(PATH에서 못 찾음)"
        if ($Name -eq "python") { $detail = "없음(PATH에서 못 찾음): 3.11 이상 설치 필요" }
        if ($Name -eq "node") { $detail = "없음(PATH에서 못 찾음): 화면 빌드에 20.19 이상 또는 22.12 이상 필요" }
        if ($Name -eq "docker") { $detail = "없음(PATH에서 못 찾음)" }
        Add-Row $sec $Name $Name "정보" $detail $flags
        return
    }
    $path = [string]$tool.Path
    $out = Invoke-Quietly $path "--version"
    switch ($Name) {
        "python" {
            $kind = ""
            if ($path -match "pyenv") { $kind = " (pyenv)" }
            elseif ($path -match "conda") { $kind = " (Anaconda)" }
            elseif ($path -match "\\WindowsApps\\") { $kind = " (스토어판)" }
            $launcher = ""
            $py = Find-Tool "py"
            if ($py) {
                $pyOut = Invoke-Quietly ([string]$py.Path) "--version"
                if ($pyOut -match "Python (\d+\.\d+(\.\d+)?)") { $launcher = ", py 런처 기본 " + $Matches[1] }
            }
            if ($out -match "Python (\d+)\.(\d+)(\.\d+)?") {
                $major = [int]$Matches[1]
                $minor = [int]$Matches[2]
                $full = ($Matches[0] -replace "Python ", "")
                if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 11)) {
                    Add-Row $sec "python" "python" "정상" ("Python " + $full + $kind + $launcher)
                } else {
                    Add-Row $sec "python" "python" "정보" ("Python " + $full + $kind + $launcher + ": 3.11 이상 필요") @{ Old = $true }
                }
            } elseif ($path -match "\\WindowsApps\\") {
                Add-Row $sec "python" "python" "정보" ("윈도우 스토어 바로가기만 있음(실제 파이썬 아님)" + $launcher + ": 3.11 이상 설치 필요") @{ Missing = $true }
            } else {
                Add-Row $sec "python" "python" "정보" ("있음, 버전 확인 실패" + $kind + $launcher)
            }
        }
        "git" {
            if ($out -match "git version (\S+)") { Add-Row $sec "git" "git" "정상" ("버전 " + $Matches[1]) }
            else { Add-Row $sec "git" "git" "정보" "있음, 버전 확인 실패" }
        }
        "node" {
            if ($out -match "v(\d+)\.(\d+)\.(\d+)") {
                $major = [int]$Matches[1]
                $minor = [int]$Matches[2]
                $ver = $Matches[0]
                $ok = ($major -ge 23) -or ($major -eq 22 -and $minor -ge 12) -or ($major -eq 20 -and $minor -ge 19)
                if ($ok) { Add-Row $sec "node" "node" "정상" ("버전 " + $ver) }
                else { Add-Row $sec "node" "node" "정보" ("버전 " + $ver + ": 화면 빌드(Vite 8)에 20.19 이상 또는 22.12 이상 필요") @{ Old = $true } }
            } else {
                Add-Row $sec "node" "node" "정보" "있음, 버전 확인 실패"
            }
        }
        "npm" {
            if ($out -match "(\d+\.\d+\.\d+)") { Add-Row $sec "npm" "npm" "정상" ("버전 " + $Matches[1]) }
            else { Add-Row $sec "npm" "npm" "정보" "있음, 버전 확인 실패" }
        }
        "docker" {
            if ($out -match "version (\d+[^,\s]*)") { Add-Row $sec "docker" "docker" "정보" ("있음, 버전 " + $Matches[1]) }
            else { Add-Row $sec "docker" "docker" "정보" "있음, 버전 확인 실패" }
        }
    }
}

function Invoke-PcChecks {
    $sec = $SecPc

    $ver = $PSVersionTable.PSVersion.ToString()
    $mode = [string]$ExecutionContext.SessionState.LanguageMode
    if ($script:FullLanguage) {
        Add-Row $sec "ps" "PowerShell" "정상" ("버전 " + $ver + ", 전체 기능 모드")
    } else {
        Add-Row $sec "ps" "PowerShell" "막힘" ("버전 " + $ver + ", 제한 모드(" + $mode + "): 회사 보안 정책이 PowerShell 기능을 막음. 이 점검은 간이 방식으로 진행(인증서 발급자 확인 생략)") @{ Clm = $true }
    }

    try {
        $fixed = ""
        foreach ($e in @(Get-ExecutionPolicy -List -ErrorAction Stop)) {
            $scope = [string]$e.Scope
            $val = [string]$e.ExecutionPolicy
            if (($scope -eq "MachinePolicy" -or $scope -eq "UserPolicy") -and $val -ne "Undefined" -and -not $fixed) { $fixed = $val }
        }
        if (-not $fixed) {
            Add-Row $sec "policy" "스크립트 실행 정책" "정상" "회사가 고정한 정책 없음. '-ExecutionPolicy Bypass'로 .ps1을 실행할 수 있음"
        } elseif ($fixed -eq "Bypass" -or $fixed -eq "Unrestricted") {
            Add-Row $sec "policy" "스크립트 실행 정책" "정상" ("회사 정책 " + $fixed + ": .ps1을 실행할 수 있음")
        } elseif ($fixed -eq "RemoteSigned") {
            Add-Row $sec "policy" "스크립트 실행 정책" "정보" "회사 정책 RemoteSigned로 고정: 이 PC에서 만든 .ps1은 실행됨. 인터넷이나 메일로 받은 .ps1은 파일 속성에서 '차단 해제'해야 실행됨" @{ Fixed = $fixed }
        } else {
            Add-Row $sec "policy" "스크립트 실행 정책" "막힘" ("회사 정책 " + $fixed + "로 고정: 서명 없는 .ps1(웹앱 실행, 주가 갱신 예약 등)은 실행이 막힘") @{ Fixed = $fixed }
        }
    } catch {
        Add-Row $sec "policy" "스크립트 실행 정책" "정보" "확인 못 함"
    }

    $winText = ""
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        $winText = ([string]$os.Caption).Trim() + " (빌드 " + [string]$os.BuildNumber + ")"
    } catch { }
    try {
        $cv = Get-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion" -ErrorAction Stop
        if (-not $winText) { $winText = [string]$cv.ProductName + " (빌드 " + [string]$cv.CurrentBuild + ")" }
        if ($cv.DisplayVersion) { $winText += ", " + [string]$cv.DisplayVersion }
    } catch { }
    if (-not $winText) { $winText = "확인 못 함" }
    Add-Row $sec "windows" "윈도우" "정보" $winText

    try {
        $groups = (& whoami /groups /fo csv /nh 2>$null) | Out-String
        if ($groups -match "S-1-16-12288") {
            Add-Row $sec "admin" "관리자 권한" "정보" "관리자 권한으로 실행 중"
        } elseif ($groups -match "S-1-5-32-544") {
            Add-Row $sec "admin" "관리자 권한" "정보" "관리자 그룹 소속(설치할 때 '관리자 권한으로 실행'을 고르면 됨)"
        } elseif ($groups) {
            Add-Row $sec "admin" "관리자 권한" "정보" "관리자 아님: 프로그램 설치나 시스템 설정 변경은 IT 요청이 필요할 수 있음" @{ NotAdmin = $true }
        } else {
            Add-Row $sec "admin" "관리자 권한" "정보" "확인 못 함"
        }
    } catch {
        Add-Row $sec "admin" "관리자 권한" "정보" "확인 못 함"
    }

    $letter = ([string]$env:SystemDrive).TrimEnd(":")
    if (-not $letter) { $letter = "C" }
    try {
        $d = Get-PSDrive -Name $letter -PSProvider FileSystem -ErrorAction Stop
        # No [Math] here: it is not allowed in constrained language mode.
        $freeGb = [double]$d.Free / 1GB
        $totalGb = ([double]$d.Free + [double]$d.Used) / 1GB
        Add-Row $sec "disk" ($letter + ": 드라이브") "정보" ("남은 공간 " + ("{0:0.0}" -f $freeGb) + "GB (전체 " + ("{0:0}" -f $totalGb) + "GB)") @{ FreeGb = $freeGb }
    } catch {
        Add-Row $sec "disk" ($letter + ": 드라이브") "정보" "남은 공간 확인 못 함"
    }

    $longText = "꺼짐: 아주 깊은 폴더(node_modules 등)에서 오류가 날 수 있음. 저장소를 짧은 경로(예: C:\rd)에 두면 대부분 피함"
    try {
        $lp = Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name "LongPathsEnabled" -ErrorAction Stop
        if ([int]$lp.LongPathsEnabled -eq 1) {
            Add-Row $sec "longpath" "긴 경로 허용" "정상" "켜짐(260자 넘는 경로 허용)"
        } else {
            Add-Row $sec "longpath" "긴 경로 허용" "정보" $longText @{ Off = $true }
        }
    } catch {
        Add-Row $sec "longpath" "긴 경로 허용" "정보" $longText @{ Off = $true }
    }

    foreach ($name in @("git", "python", "node", "npm", "docker")) {
        Write-Progress-Line ("확인 중: " + $name)
        try { Add-ToolRow $name } catch { Add-Row $sec $name $name "정보" "확인 못 함" }
    }
}

# ---------------------------------------------------------------- proxy checks

function Invoke-ProxyChecks {
    $sec = $SecProxy

    foreach ($name in @("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")) {
        $val = [string](Get-Item -Path ("Env:" + $name) -ErrorAction SilentlyContinue).Value
        if (-not $val) {
            Add-Row $sec ("env_" + $name) ("환경 변수 " + $name) "정보" "설정 안 됨"
            continue
        }
        if ($name -eq "NO_PROXY") {
            $n = @($val -split "[,;]" | Where-Object { $_.Trim() }).Count
            Add-Row $sec ("env_" + $name) ("환경 변수 " + $name) "정보" ("설정됨: 예외 주소 " + $n + "개")
            continue
        }
        $safe = Get-SafeProxyText $val
        $txt = "설정됨: " + $safe.Text
        if ($safe.HadCredential) { $txt += " (로그인 정보가 들어 있음, 표시하지 않음)" }
        Add-Row $sec ("env_" + $name) ("환경 변수 " + $name) "정보" $txt
        if ($name -eq "HTTPS_PROXY" -and $safe.Text -and $script:FullLanguage) {
            try {
                $hp = Split-HostPort $safe.Text
                if ($hp.Port -gt 0) {
                    $script:EnvProxy = New-Object System.Net.WebProxy(("http://" + $hp.Host + ":" + $hp.Port))
                    $script:EnvProxy.Credentials = [System.Net.CredentialCache]::DefaultCredentials
                    $script:EnvProxyText = $hp.Host + ":" + $hp.Port
                }
            } catch { $script:EnvProxy = $null }
        }
    }

    $parts = @()
    $sysOn = $false
    try {
        $is = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings" -ErrorAction Stop
        if ([int]$is.ProxyEnable -eq 1 -and $is.ProxyServer) {
            $parts += ("수동 설정 " + (Get-SafeProxyText ([string]$is.ProxyServer)).Text)
            $sysOn = $true
        }
        if ($is.AutoConfigURL) {
            $script:PacHost = Get-UrlHost ([string]$is.AutoConfigURL)
            $parts += ("자동 구성 스크립트(PAC) " + $script:PacHost)
            $sysOn = $true
        }
    } catch { }
    if ($script:FullLanguage) {
        try {
            $script:SystemProxy = [System.Net.WebRequest]::GetSystemWebProxy()
            $script:SystemProxy.Credentials = [System.Net.CredentialCache]::DefaultCredentials
            $u = New-Object System.Uri("https://github.com/")
            $p = $script:SystemProxy.GetProxy($u)
            if ($p -and $p.AbsoluteUri -ne $u.AbsoluteUri) {
                $parts = @("github.com은 프록시 " + $p.Host + ":" + $p.Port + " 경유") + $parts
                $sysOn = $true
            } else {
                $parts = @("github.com은 직접 연결") + $parts
            }
        } catch {
            $parts += "실제 적용 값 확인 못 함"
        }
    }
    if ($parts.Count -eq 0) { $parts = @("프록시 없음(직접 연결)") }
    Add-Row $sec "sysproxy" "윈도우 시스템 프록시" "정보" ($parts -join ", ") @{ On = $sysOn }

    try {
        $w = @(& netsh winhttp show proxy 2>$null)
        $srv = ""
        foreach ($line in $w) {
            if ([string]$line -match "(?i)(proxy server|프록시 서버)[^:]*:\s*(\S.*)$") {
                $srv = $Matches[2].Trim()
                break
            }
        }
        if ($srv) {
            Add-Row $sec "winhttp" "WinHTTP 프록시" "정보" ("프록시 " + (Get-SafeProxyText $srv).Text + " (윈도우 서비스와 일부 프로그램이 씀)")
        } elseif (($w -join " ") -match "(?i)direct access|직접 액세스") {
            Add-Row $sec "winhttp" "WinHTTP 프록시" "정보" "직접 연결(프록시 없음)"
        } else {
            Add-Row $sec "winhttp" "WinHTTP 프록시" "정보" "확인 못 함"
        }
    } catch {
        Add-Row $sec "winhttp" "WinHTTP 프록시" "정보" "확인 못 함"
    }

    if ($Proxy) {
        $safe = Get-SafeProxyText $Proxy
        $hp = Split-HostPort $safe.Text
        if ($hp.Port -gt 0) {
            $script:ExplicitProxyText = $hp.Host + ":" + $hp.Port
            if ($script:FullLanguage) {
                $script:ExplicitProxy = New-Object System.Net.WebProxy(("http://" + $script:ExplicitProxyText))
                $script:ExplicitProxy.Credentials = [System.Net.CredentialCache]::DefaultCredentials
            }
            $txt = "모든 HTTPS 대상을 " + $script:ExplicitProxyText + " 경유로도 확인함"
            if ($safe.HadCredential) { $txt += " (넣은 로그인 정보는 쓰지 않음)" }
            Add-Row $sec "argproxy" "지정한 프록시(-Proxy)" "정보" $txt
        } else {
            Add-Row $sec "argproxy" "지정한 프록시(-Proxy)" "건너뜀" "형식이 맞지 않음: -Proxy 호스트:포트 (예: proxy.example.com:8080)"
        }
    }
}

# ---------------------------------------------------------------- HTTPS checks

function Get-HttpsVerdictFull {
    # Full language mode: DNS -> TCP -> TLS (issuer) directly, plus a GET through the proxy when one applies.
    param([string]$HostName, [int]$Port)
    $label = $HostName
    if ($Port -ne 443) { $label = $HostName + ":" + $Port }
    $flags = @{}

    $directOk = $false
    $directError = ""
    $issuer = ""
    $root = ""
    $policy = ""
    $sinkhole = ""
    $dns = Resolve-HostAddress $HostName
    if ($dns.Ok) {
        if ($dns.Text -ne $HostName -and (Test-PrivateAddress $dns.Text)) { $sinkhole = $dns.Text }
        $tcp = Connect-Tcp $dns.Address $Port
        if ($tcp.Ok) {
            $tls = Test-TlsHandshake $tcp.Client $HostName
            try { $tcp.Client.Close() } catch { }
            if ($tls.Ok) {
                $directOk = $true
                $issuer = $tls.Issuer
                $root = $tls.Root
                $policy = $tls.PolicyErrors
            } else {
                $directError = $tls.Error
            }
        } else {
            if ($Port -eq 443) { $directError = "443 포트 " + $tcp.Error } else { $directError = $tcp.Error }
        }
    } else {
        $directError = $dns.Error
    }

    $px = $null
    $pinfo = $null
    $url = "https://" + $label + "/"
    try { $pinfo = Get-ProxyForUrl $url } catch { $pinfo = $null }
    if ($pinfo) { $px = Invoke-ProxyGet $url $pinfo.Proxy }

    $verdict = ""
    $detail = ""
    if ($directOk) {
        $issuerName = Get-IssuerName $issuer
        $public = Test-WordIn $issuer $PublicIssuerWords
        $vendor = Test-WordIn ($issuer + ", " + $root) $InspectorWords
        if ($public -and $policy -eq "None") {
            $verdict = "정상"
            $detail = $label + " 연결 정상, 인증서 발급 " + $issuerName
        } else {
            $verdict = "가로채기 의심"
            $flags["Intercept"] = $true
            $detail = $label + " 연결은 되나 인증서 발급자가 '" + $issuerName + "'"
            if (-not $public) { $detail += "(흔한 공인 인증기관 이름이 아님)" }
            if ($vendor) { $detail += ", 보안 장비/백신 이름 " + $vendor }
            if ($policy -eq "None") {
                $detail += ". 윈도우는 신뢰함(회사 인증서가 설치된 것으로 보임)"
            } else {
                $why = @()
                if ($policy -match "NameMismatch") { $why += "이름 불일치" }
                if ($policy -match "ChainErrors") { $why += "신뢰할 수 없는 발급자" }
                if ($policy -match "NotAvailable") { $why += "인증서 없음" }
                $detail += ". 윈도우도 신뢰하지 않음(" + ($why -join ", ") + ")"
            }
            if ($root -and $root -ne $issuer) { $detail += ". 최상위 인증서 " + (Get-IssuerName $root) }
        }
        if ($px) {
            if ($px.Reached) { $detail += ". " + $pinfo.Source + " " + $pinfo.Text + " 경유도 됨(HTTP " + $px.Status + ")" }
            else { $detail += ". " + $pinfo.Source + " " + $pinfo.Text + " 경유는 실패: " + $px.Error }
            if ($px.AuthRequired) { $flags["ProxyAuth"] = $true }
        }
    } elseif ($px -and $px.Reached) {
        $flags["ProxyOnly"] = $true
        $issuerName = Get-IssuerName $px.Issuer
        $public = Test-WordIn $px.Issuer $PublicIssuerWords
        $head = $label + " 직접 연결 실패: " + $directError + ". " + $pinfo.Source + " " + $pinfo.Text + " 경유로는 됨(HTTP " + $px.Status + ")"
        if ($public) {
            $verdict = "정상"
            $detail = $head + ", 인증서 발급 " + $issuerName
        } else {
            $verdict = "가로채기 의심"
            $flags["Intercept"] = $true
            $detail = $head + ", 인증서 발급자가 '" + $issuerName + "'(흔한 공인 인증기관 이름이 아님). 윈도우는 신뢰함(회사 인증서가 설치된 것으로 보임)"
        }
    } elseif ($px -and $px.TrustFailure) {
        $verdict = "가로채기 의심"
        $flags["Intercept"] = $true
        $flags["ProxyOnly"] = $true
        $detail = $label + " 직접 연결 실패: " + $directError + ". " + $pinfo.Source + " " + $pinfo.Text + " 경유로는 닿지만 인증서를 윈도우가 신뢰하지 않음"
        if ($px.Issuer) { $detail += "(발급자 '" + (Get-IssuerName $px.Issuer) + "')" }
    } else {
        $verdict = "막힘"
        $detail = $label + " " + $directError
        if ($px) {
            $detail += ". " + $pinfo.Source + " " + $pinfo.Text + " 경유도 실패: " + $px.Error
            if ($px.AuthRequired) { $flags["ProxyAuth"] = $true }
        } else {
            $detail += ". 설정된 프록시 없음"
        }
    }
    if ($sinkhole) { $detail += ". DNS가 사내 주소 " + $sinkhole + "를 돌려줌(차단 페이지일 수 있음)" }
    return @{ Verdict = $verdict; Detail = $detail; Flags = $flags }
}

function Get-HttpsVerdictSimple {
    # Constrained language mode: Invoke-WebRequest only (system proxy or -Proxy), no certificate details.
    param([string]$HostName, [int]$Port)
    $label = $HostName
    if ($Port -ne 443) { $label = $HostName + ":" + $Port }
    $flags = @{}
    $args2 = @{
        Uri = ("https://" + $label + "/")
        UseBasicParsing = $true
        TimeoutSec = $TimeoutSec
        MaximumRedirection = 0
        ErrorAction = "Stop"
    }
    if ($script:ExplicitProxyText) {
        $args2["Proxy"] = "http://" + $script:ExplicitProxyText
        $args2["ProxyUseDefaultCredentials"] = $true
    }
    $status = 0
    $statusText = ""
    $err = ""
    $trust = $false
    try {
        $resp = Invoke-WebRequest @args2
        $status = [int]$resp.StatusCode
    } catch {
        $r = $_.Exception.Response
        if ($r) {
            try { $status = [int]$r.StatusCode } catch { $status = 0 }
        }
        # PS 5.1 reports a 3xx answer under -MaximumRedirection 0 as this error
        # id, without the response: the target did answer.
        if ($status -eq 0 -and ([string]$_.FullyQualifiedErrorId) -like "MaximumRedirectExceeded*") {
            $status = 300
            $statusText = "3xx 다른 주소로 안내"
        }
        if ($status -eq 0) {
            $st = [string]$_.Exception.Status
            if ($st -eq "TrustFailure") { $trust = $true }
            if ($st) { $err = Get-WebErrorText $st } else { $err = "요청 실패(" + (Get-ShortText $_.Exception.Message 60) + ")" }
        }
    }
    if ($status -eq 407) {
        $flags["ProxyAuth"] = $true
        return @{ Verdict = "막힘"; Detail = ($label + " 프록시가 로그인(인증)을 요구함(HTTP 407)"); Flags = $flags }
    }
    if ($status -gt 0) {
        if (-not $statusText) { $statusText = [string]$status }
        return @{ Verdict = "정상"; Detail = ($label + " 접속됨(HTTP " + $statusText + "). 제한 모드라 인증서 발급자는 확인 못 함"); Flags = $flags }
    }
    if ($trust) {
        $flags["Intercept"] = $true
        return @{ Verdict = "가로채기 의심"; Detail = ($label + " 닿지만 인증서를 윈도우가 신뢰하지 않음"); Flags = $flags }
    }
    return @{ Verdict = "막힘"; Detail = ($label + " " + $err); Flags = $flags }
}

# ---------------------------------------------------------------- direct TCP checks

function Get-TcpVerdictFull {
    param([string]$HostName, [int]$Port, [string]$ProbeKind)
    $label = $HostName + ":" + $Port
    $dns = Resolve-HostAddress $HostName
    if (-not $dns.Ok) { return @{ Verdict = "막힘"; Detail = ($label + " " + $dns.Error); Flags = @{} } }
    $tcp = Connect-Tcp $dns.Address $Port
    if (-not $tcp.Ok) { return @{ Verdict = "막힘"; Detail = ($label + " " + $tcp.Error); Flags = @{} } }
    try {
        if ($ProbeKind -eq "pg") {
            $reply = Get-ProbeReply $tcp.Client (New-PostgresProbe) 1
            if ($reply.Count -eq 0) {
                return @{ Verdict = "막힘"; Detail = ($label + " 연결은 되나 PostgreSQL 응답 없음(보안 장비가 내용을 막는 모양)"); Flags = @{} }
            }
            $first = $reply.Bytes[0]
            if ($first -eq 83) { return @{ Verdict = "정상"; Detail = ($label + " 연결 정상, PostgreSQL 응답 확인(암호화 지원)"); Flags = @{} } }
            if ($first -eq 78) { return @{ Verdict = "정상"; Detail = ($label + " 연결 정상, PostgreSQL 응답 확인(암호화 미지원)"); Flags = @{} } }
            if ($first -eq 69) { return @{ Verdict = "정상"; Detail = ($label + " 연결 정상, PostgreSQL 응답 확인(오류 응답)"); Flags = @{} } }
            return @{ Verdict = "막힘"; Detail = ($label + " 연결은 되나 PostgreSQL이 아닌 응답(중간 장비가 가로챈 모양)"); Flags = @{} }
        }
        if ($ProbeKind -eq "mtproto") {
            $reply = Get-ProbeReply $tcp.Client (New-TelegramProbe) 25
            if ($reply.Count -eq 0) {
                return @{ Verdict = "막힘"; Detail = ($label + " 연결은 되나 텔레그램 응답 없음(보안 장비가 내용을 막는 모양)"); Flags = @{} }
            }
            if (Test-TelegramReply $reply) {
                return @{ Verdict = "정상"; Detail = ($label + " 연결 정상, 텔레그램 서버 응답 확인"); Flags = @{} }
            }
            return @{ Verdict = "막힘"; Detail = ($label + " 연결은 되나 텔레그램이 아닌 응답(중간 장비가 가로챈 모양)"); Flags = @{} }
        }
        return @{ Verdict = "정상"; Detail = ($label + " 연결 정상"); Flags = @{} }
    } finally {
        try { $tcp.Client.Close() } catch { }
    }
}

function Get-TcpVerdictSimple {
    param([string]$HostName, [int]$Port)
    $label = $HostName + ":" + $Port
    try {
        $ok = Test-NetConnection -ComputerName $HostName -Port $Port -InformationLevel Quiet -WarningAction SilentlyContinue -ErrorAction Stop
        if ($ok) { return @{ Verdict = "정상"; Detail = ($label + " 연결 정상(제한 모드라 서버 응답 확인은 생략)"); Flags = @{} } }
        return @{ Verdict = "막힘"; Detail = ($label + " 연결 안 됨"); Flags = @{} }
    } catch {
        return @{ Verdict = "건너뜀"; Detail = ($label + " 제한 모드라 확인 못 함(Test-NetConnection 사용 불가)"); Flags = @{} }
    }
}

# ---------------------------------------------------------------- targets

function Get-Targets {
    $list = @()

    $supabaseHost = ""
    $supabaseNote = ""
    if ($SupabaseRef) {
        $v = ([string]$SupabaseRef).Trim().ToLower()
        if ($v -match "^(?:https?://)?([a-z0-9]+)\.supabase\.(co|in)") { $supabaseHost = $Matches[1] + ".supabase." + $Matches[2] }
        elseif ($v -match "^[a-z0-9]{6,40}$") { $supabaseHost = $v + ".supabase.co" }
        else { $supabaseNote = "형식이 맞지 않음: -SupabaseRef에는 프로젝트 ID(영문 소문자와 숫자)만 넣음" }
    }
    $r2Host = ""
    $r2Note = ""
    if ($R2Endpoint) {
        $hp = Split-HostPort $R2Endpoint
        if ($hp.Host -and $hp.Port -ge 0) { $r2Host = $hp.Host.ToLower() } else { $r2Note = "형식이 맞지 않음: -R2Endpoint https://<계정ID>.r2.cloudflarestorage.com" }
    }
    $poolHost = ""
    $poolNote = ""
    if ($PoolerHost) {
        $hp = Split-HostPort $PoolerHost
        if ($hp.Host -and $hp.Port -ge 0) { $poolHost = $hp.Host.ToLower() } else { $poolNote = "형식이 맞지 않음: -PoolerHost 풀러 주소(예: aws-0-ap-northeast-2.pooler.supabase.com)" }
    }

    $list += @{ Kind = "https"; Key = "github"; Name = "GitHub (코드 받기)"; Host = "github.com"; Port = 443 }
    $list += @{ Kind = "https"; Key = "codeload"; Name = "GitHub 압축 받기"; Host = "codeload.github.com"; Port = 443 }
    $list += @{ Kind = "https"; Key = "ghapi"; Name = "GitHub API"; Host = "api.github.com"; Port = 443 }
    $list += @{ Kind = "https"; Key = "pypi"; Name = "PyPI (파이썬 패키지)"; Host = "pypi.org"; Port = 443 }
    $list += @{ Kind = "https"; Key = "pyfiles"; Name = "PyPI 파일 서버"; Host = "files.pythonhosted.org"; Port = 443 }
    $list += @{ Kind = "https"; Key = "npm"; Name = "npm (화면 패키지)"; Host = "registry.npmjs.org"; Port = 443 }
    $list += @{ Kind = "https"; Key = "supabase"; Name = "Supabase (DB 웹 접속)"; Host = $supabaseHost; Port = 443; Param = "-SupabaseRef <프로젝트 ID>"; Note = $supabaseNote }
    $list += @{ Kind = "https"; Key = "r2"; Name = "Cloudflare R2 (PDF 보관)"; Host = $r2Host; Port = 443; Param = "-R2Endpoint https://<계정ID>.r2.cloudflarestorage.com"; Note = $r2Note }
    $list += @{ Kind = "https"; Key = "anthropic"; Name = "Anthropic API (AI)"; Host = "api.anthropic.com"; Port = 443 }
    $list += @{ Kind = "https"; Key = "openai"; Name = "OpenAI API (AI)"; Host = "api.openai.com"; Port = 443 }
    $list += @{ Kind = "https"; Key = "tgapi"; Name = "텔레그램 웹 API (참고)"; Host = "api.telegram.org"; Port = 443 }

    foreach ($item in @($ExtraHttps | ForEach-Object { ([string]$_) -split "," } | Where-Object { $_.Trim() })) {
        $hp = Split-HostPort $item.Trim()
        $port = $hp.Port
        if ($port -eq 0) { $port = 443 }
        if ($hp.Host -and $port -gt 0) {
            $list += @{ Kind = "https"; Key = "extra"; Name = "추가 확인 (HTTPS)"; Host = $hp.Host; Port = $port }
        } else {
            $list += @{ Kind = "https"; Key = "extra"; Name = "추가 확인 (HTTPS)"; Host = ""; Port = 443; Param = "-ExtraHttps 호스트[:포트]"; Note = "형식이 맞지 않음: -ExtraHttps 호스트[:포트]" }
        }
    }

    $list += @{ Kind = "tcp"; Key = "pg5432"; Name = "Supabase DB 직접 5432"; Host = $poolHost; Port = 5432; Probe = "pg"; Param = "-PoolerHost <풀러 주소>"; Note = $poolNote }
    $list += @{ Kind = "tcp"; Key = "pg6543"; Name = "Supabase DB 직접 6543"; Host = $poolHost; Port = 6543; Probe = "pg"; Param = "-PoolerHost <풀러 주소>"; Note = $poolNote }
    $list += @{ Kind = "tcp"; Key = "tgdc"; Name = "텔레그램 서버 1"; Host = "149.154.167.50"; Port = 443; Probe = "mtproto" }
    $list += @{ Kind = "tcp"; Key = "tgdc"; Name = "텔레그램 서버 2"; Host = "149.154.167.51"; Port = 443; Probe = "mtproto" }
    $list += @{ Kind = "tcp"; Key = "tgdc"; Name = "텔레그램 서버 3"; Host = "149.154.175.53"; Port = 443; Probe = "mtproto" }

    foreach ($item in @($ExtraTcp | ForEach-Object { ([string]$_) -split "," } | Where-Object { $_.Trim() })) {
        $hp = Split-HostPort $item.Trim()
        if ($hp.Host -and $hp.Port -gt 0) {
            $list += @{ Kind = "tcp"; Key = "extra"; Name = "추가 확인 (직접 연결)"; Host = $hp.Host; Port = $hp.Port; Probe = "" }
        } else {
            $list += @{ Kind = "tcp"; Key = "extra"; Name = "추가 확인 (직접 연결)"; Host = ""; Port = 0; Param = "-ExtraTcp 호스트:포트"; Note = "형식이 맞지 않음: -ExtraTcp 호스트:포트" }
        }
    }
    return $list
}

function Invoke-NetworkChecks {
    $targets = @(Get-Targets)
    $todo = @($targets | Where-Object { $_.Host })
    $i = 0
    foreach ($t in $targets) {
        if ($t.Kind -eq "https") { $sec = $SecHttps } else { $sec = $SecTcp }
        if (-not $t.Host) {
            $why = $t.Note
            if (-not $why) { $why = "확인하려면 " + $t.Param + " 를 주고 다시 실행" }
            Add-Row $sec $t.Key $t.Name "건너뜀" $why
            continue
        }
        $i++
        Write-Progress-Line ("확인 중 (" + $i + "/" + $todo.Count + "): " + $t.Host + ":" + $t.Port)
        try {
            if ($t.Kind -eq "https") {
                if ($script:FullLanguage) { $res = Get-HttpsVerdictFull $t.Host $t.Port }
                else { $res = Get-HttpsVerdictSimple $t.Host $t.Port }
            } else {
                if ($script:FullLanguage) { $res = Get-TcpVerdictFull $t.Host $t.Port $t.Probe }
                else { $res = Get-TcpVerdictSimple $t.Host $t.Port }
            }
            if ($t.Key -eq "r2" -and $res.Verdict -eq "막힘" -and $res.Detail -match "TLS") {
                $res.Detail += ". R2 계정 ID가 틀려도 이렇게 나오니 주소를 먼저 확인"
            }
            Add-Row $sec $t.Key $t.Name $res.Verdict $res.Detail $res.Flags
        } catch {
            Add-Row $sec $t.Key $t.Name "건너뜀" ($t.Host + " 확인 중 오류: " + (Get-ShortText $_.Exception.Message 60))
        }
    }
}

# ---------------------------------------------------------------- summary

function Get-KeyRows {
    param([string[]]$Keys)
    return @($script:Rows | Where-Object { $Keys -contains $_.Key })
}

function Test-KeyVerdict {
    param([string[]]$Keys, [string]$Verdict)
    return (@(Get-KeyRows $Keys | Where-Object { $_.Verdict -eq $Verdict }).Count -gt 0)
}

function Test-AnyFlag {
    param([string]$Flag, [string[]]$Keys = @())
    $rows = $script:Rows
    if ($Keys.Count -gt 0) { $rows = Get-KeyRows $Keys }
    return (@($rows | Where-Object { $_.Flags -and $_.Flags[$Flag] }).Count -gt 0)
}

function Get-SummaryLines {
    $lines = @()
    $webKeys = @("github", "codeload", "ghapi", "pypi", "pyfiles", "npm", "supabase", "r2", "anthropic", "openai", "tgapi")
    $tested = @(Get-KeyRows $webKeys | Where-Object { $_.Verdict -ne "건너뜀" })
    $blocked = @($tested | Where-Object { $_.Verdict -eq "막힘" })
    if ($tested.Count -gt 0 -and $blocked.Count -eq $tested.Count) {
        $lines += "외부 인터넷 주소가 모두 막힘 -> 이 PC가 인터넷과 분리(망분리)된 것으로 보임. 이 PC에서 웹앱을 돌리려면 정보보호팀에 위 주소들의 접속 허용(예외 신청)을 문의해야 함"
    }
    if (Test-KeyVerdict @("github", "codeload") "막힘") {
        $lines += "GitHub이 막힘 -> 코드를 받을 수 없음(git clone, pull 불가)"
    } elseif (Test-KeyVerdict @("ghapi") "막힘") {
        $lines += "GitHub API만 막힘 -> 코드 받기는 되지만 gh 명령 같은 GitHub 연동은 안 됨"
    }
    if (Test-KeyVerdict @("pypi", "pyfiles") "막힘") {
        $lines += "PyPI가 막힘 -> 파이썬 라이브러리를 설치할 수 없음(pip install 불가). 회사 내부 패키지 저장소(미러)가 있는지 IT에 확인"
    }
    if (Test-KeyVerdict @("npm") "막힘") {
        $lines += "npm이 막힘 -> 화면(React) 빌드용 패키지를 설치할 수 없음. 화면은 다른 PC에서 빌드한 결과(frontend/dist)를 가져와야 함"
    }
    $supabaseBlocked = Test-KeyVerdict @("supabase") "막힘"
    if ($supabaseBlocked) {
        $lines += "Supabase가 막힘 -> 웹앱, 수집, 분류가 DB를 읽고 쓸 수 없음. 이 PC에서는 웹앱을 돌릴 수 없음"
    }
    $pg5 = Test-KeyVerdict @("pg5432") "막힘"
    $pg6 = Test-KeyVerdict @("pg6543") "막힘"
    if ($pg5 -and $pg6) {
        $lines += "PostgreSQL 5432/6543이 막힘 -> 분류 명령(tag)을 이 PC에서 못 돌림. 웹앱과 수집은 443만으로 가능"
    } elseif ($pg6 -and (Test-KeyVerdict @("pg5432") "정상")) {
        $lines += "6543만 막히고 5432는 열림 -> 분류 명령(tag)의 DB 주소를 5432(세션 방식) 쪽으로 바꿔 쓰는 방법을 검토"
    }
    if (Test-KeyVerdict @("tgdc") "막힘") {
        $lines += "텔레그램 서버가 막힘 -> 수집(collect)을 이 PC에서 못 돌림. 수집은 다른 곳(집 PC나 클라우드 서버)에서 돌리는 방법을 검토"
    }
    if (Test-AnyFlag "Intercept") {
        $lines += "인증서 가로채기가 의심됨 -> 회사 루트 인증서를 파이썬, node, git에 알려 줘야 함(SSL_CERT_FILE, NODE_EXTRA_CA_CERTS, git은 http.sslBackend=schannel). 회사 인증서 파일은 IT에 요청"
    }
    if (Test-KeyVerdict @("r2") "막힘") {
        $t = "R2가 막힘 -> PDF 보관 방식을 다시 정해야 함"
        if (Test-KeyVerdict @("supabase") "정상") { $t += "(예: 열려 있는 Supabase의 파일 저장소)" }
        $lines += $t
    }
    if (Test-KeyVerdict @("anthropic") "막힘") {
        $lines += "Anthropic API가 막힘 -> Claude를 쓰는 AI 기능(분류, 분석, 비교)을 이 PC에서 못 돌림"
    }
    if (Test-KeyVerdict @("openai") "막힘") {
        $lines += "OpenAI API가 막힘 -> OpenAI를 쓰는 기능을 이 PC에서 못 돌림"
    }
    if (Test-AnyFlag "ProxyOnly") {
        $lines += "회사 프록시를 거쳐야만 밖으로 나감 -> 파이썬, git, npm에 프록시 주소를 알려 줘야 함(HTTPS_PROXY 환경 변수 등). 텔레그램 수집과 DB 직접 연결(5432/6543)은 이 프록시를 탈 수 없음"
    }
    if (Test-AnyFlag "ProxyAuth") {
        $lines += "프록시가 로그인(인증)을 요구함 -> 파이썬, git에서 프록시를 쓰는 방법을 IT에 문의"
    }
    if ($script:PacHost) {
        $lines += "자동 구성 스크립트(PAC)로 프록시를 정함 -> 파이썬, git, npm은 PAC를 읽지 못함. 실제 프록시 주소(호스트:포트)를 IT에 물어봐야 함"
    }
    if (Test-AnyFlag "Clm") {
        $lines += "PowerShell 제한 모드 -> 회사 보안 정책. 프로젝트의 .ps1(웹앱 실행, 주가 갱신 예약)이 막힐 수 있어 IT 확인 필요"
    }
    $policyRow = @(Get-KeyRows @("policy") | Where-Object { $_.Flags["Fixed"] })
    if ($policyRow.Count -gt 0) {
        $fixed = [string]$policyRow[0].Flags["Fixed"]
        if ($fixed -eq "RemoteSigned") {
            $lines += "스크립트 실행 정책이 회사 정책(RemoteSigned)으로 고정 -> 인터넷이나 메일로 받은 .ps1은 '차단 해제' 후 실행"
        } else {
            $lines += "스크립트 실행 정책이 회사 정책(" + $fixed + ")으로 고정 -> 프로젝트의 .ps1을 돌리려면 IT 예외가 필요"
        }
    }
    if ((Test-AnyFlag "Missing" @("python")) -or (Test-AnyFlag "Old" @("python"))) {
        $lines += "파이썬 3.11 이상이 없음 -> 설치 필요"
    }
    if (Test-AnyFlag "Missing" @("git")) {
        $lines += "git이 없음 -> 코드를 받으려면 설치 필요"
    }
    if ((Test-AnyFlag "Missing" @("node")) -or (Test-AnyFlag "Old" @("node")) -or (Test-AnyFlag "Missing" @("npm"))) {
        $lines += "node(또는 npm)가 없거나 낮음 -> 화면을 이 PC에서 빌드하려면 20.19 이상 또는 22.12 이상 설치 필요"
    }
    if (Test-AnyFlag "NotAdmin") {
        $lines += "관리자 권한이 없음 -> 프로그램 설치와 시스템 설정 변경은 IT에 요청해야 할 수 있음"
    }
    if (Test-AnyFlag "Off" @("longpath")) {
        $lines += "긴 경로 허용이 꺼짐 -> 저장소를 짧은 경로(예: C:\rd)에 두면 대부분 문제없음"
    }
    $diskRow = @(Get-KeyRows @("disk") | Where-Object { $_.Flags.ContainsKey("FreeGb") })
    if ($diskRow.Count -gt 0 -and [double]$diskRow[0].Flags["FreeGb"] -lt 60) {
        $lines += "시스템 드라이브 남은 공간이 60GB 미만 -> PDF 원본(약 44GB)을 이 PC에도 내려받을 계획이면 모자랄 수 있음"
    }
    return $lines
}

# ---------------------------------------------------------------- report

function Write-Report {
    $width = 0
    try { $width = [int]$Host.UI.RawUI.WindowSize.Width } catch { $width = 0 }
    if ($width -lt 100) { $width = 120 }
    if ($width -gt 160) { $width = 160 }
    $width = $width - 1
    $itemW = 26
    $verdW = 14
    $detW = $width - 2 - $itemW - 1 - $verdW - 1
    if ($detW -lt 30) { $detW = 30 }

    Write-Line ""
    Write-Line "회사 PC 네트워크와 정책 점검 결과 (check-network.ps1)"
    Write-Line ("점검 시각: " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + "   단계별 제한 시간: " + $TimeoutSec + "초")
    Write-Line "판정: 정상 = 문제없음 / 막힘 = 연결 안 됨 / 가로채기 의심 = 회사 장비가 암호화를 풀어 보는 듯함"
    Write-Line "      건너뜀 = 값을 안 줘서 안 봄 / 정보 = 좋고 나쁨이 없는 사실"
    Write-Line ""
    Write-Line ("  " + (Format-Cell "항목" $itemW) + " " + (Format-Cell "판정" $verdW) + " " + "내용")
    Write-Line ("  " + ("-" * $itemW) + " " + ("-" * $verdW) + " " + ("-" * $detW))

    $lastSec = ""
    foreach ($row in $script:Rows) {
        if ($row.Sec -ne $lastSec) {
            Write-Line ("[" + $row.Sec + "]")
            $lastSec = $row.Sec
        }
        $itemLines = @(Split-ByWidth $row.Name $itemW)
        $detLines = @(Split-ByWidth $row.Detail $detW)
        $n = $itemLines.Count
        if ($detLines.Count -gt $n) { $n = $detLines.Count }
        for ($i = 0; $i -lt $n; $i++) {
            $it = ""
            if ($i -lt $itemLines.Count) { $it = $itemLines[$i] }
            $vd = ""
            if ($i -eq 0) { $vd = $row.Verdict }
            $dt = ""
            if ($i -lt $detLines.Count) { $dt = $detLines[$i] }
            $left = "  " + (Format-Cell $it $itemW) + " "
            $mid = (Format-Cell $vd $verdW) + " "
            $script:ReportLines += ($left + $mid + $dt).TrimEnd()
            Write-Host $left -NoNewline
            if ($vd) { Write-Host $mid -NoNewline -ForegroundColor (Get-VerdictColor $vd) } else { Write-Host $mid -NoNewline }
            Write-Host $dt
        }
    }

    $counts = @()
    foreach ($v in @("정상", "막힘", "가로채기 의심", "건너뜀", "정보")) {
        $counts += ($v + " " + @($script:Rows | Where-Object { $_.Verdict -eq $v }).Count)
    }
    Write-Line ""
    Write-Line ("합계: " + ($counts -join ", "))
    Write-Line ""
    Write-Line "무엇을 뜻하나"
    $summary = @(Get-SummaryLines)
    if ($summary.Count -eq 0) {
        $summary = @("막힌 곳이 없음 -> 이 PC에서 설치와 이전을 진행해도 됨")
    }
    if (@($script:Rows | Where-Object { $_.Verdict -eq "건너뜀" }).Count -gt 0) {
        $summary += "건너뜀 항목은 그 줄에 적힌 값을 주고 다시 실행하면 확인됨"
    }
    foreach ($s in $summary) {
        $wrapped = @(Split-ByWidth $s ($width - 4))
        for ($i = 0; $i -lt $wrapped.Count; $i++) {
            if ($i -eq 0) { Write-Line ("  - " + $wrapped[$i]) } else { Write-Line ("    " + $wrapped[$i]) }
        }
    }
    Write-Line ""
    Write-Line "이 점검은 연결이 되는지만 본다. 회사 규정상 써도 되는지는 정보보호팀 확인이 따로 필요하다."
}

# ---------------------------------------------------------------- main

$exitCode = 0
try {
    if ($script:FullLanguage) {
        # Old .NET defaults may leave TLS 1.2 off for HttpWebRequest. Process-local.
        try {
            $sp = [System.Net.ServicePointManager]::SecurityProtocol
            if ([int]$sp -ne 0 -and -not (([int]$sp -band 3072) -eq 3072)) {
                [System.Net.ServicePointManager]::SecurityProtocol = $sp -bor [System.Net.SecurityProtocolType]::Tls12
            }
        } catch { }
    }
    Write-Host "회사 PC 네트워크와 정책을 점검합니다. 보통 1분 안에 끝납니다(다 막힌 네트워크에서는 몇 분)." -ForegroundColor White
    Invoke-PcChecks
    Invoke-ProxyChecks
    Invoke-NetworkChecks
    Write-Report
} catch {
    Write-Host ("점검 스크립트 오류로 중간에 멈췄습니다: " + (Get-ShortText $_.Exception.Message 200)) -ForegroundColor Red
    $exitCode = 1
}

if ($exitCode -eq 0 -and $OutFile) {
    try {
        $parent = Split-Path -Parent $OutFile
        if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {
            throw ("저장할 폴더가 없습니다(" + $parent + ")")
        }
        Set-Content -LiteralPath $OutFile -Value $script:ReportLines -Encoding UTF8 -ErrorAction Stop
        Write-Host ""
        Write-Host ("결과를 저장했습니다: " + $OutFile) -ForegroundColor White
    } catch {
        Write-Host ("결과 파일을 저장하지 못했습니다: " + (Get-ShortText $_.Exception.Message 200)) -ForegroundColor Red
        $exitCode = 1
    }
}
exit $exitCode

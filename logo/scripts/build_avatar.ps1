param([string]$Root = '')
Add-Type -AssemblyName System.Drawing
$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($Root)) {
    $Root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
} elseif (-not [IO.Path]::IsPathRooted($Root)) {
    $Root = [IO.Path]::GetFullPath((Join-Path (Get-Location).Path $Root))
} else {
    $Root = [IO.Path]::GetFullPath($Root)
}
$fontPath = Join-Path $Root 'fonts\Barlow-Bold.ttf'
$fullOut  = Join-Path $Root 'build\xyocr-avatar-1536.png'
$finalOut = Join-Path $Root 'xyocr-avatar-512.png'
$buildDir = Join-Path $Root 'build'
$logDir   = Join-Path (Split-Path -Parent $Root) 'logs'
if (-not (Test-Path -LiteralPath $buildDir)) { New-Item -ItemType Directory -Path $buildDir -Force | Out-Null }

$W = 1536; $H = 1536
$bmp = New-Object System.Drawing.Bitmap $W, $H, ([System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$g.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality

# Background
$g.Clear([System.Drawing.Color]::FromArgb(255, 26, 32, 45))

# Drafting grid
$gridPen = New-Object System.Drawing.Pen ([System.Drawing.Color]::FromArgb(255, 39, 47, 62)), 2.6
$pitch = 96.0
for ($k = 0; $k -le 16; $k++) {
    $p = [single]($k * $pitch)
    $g.DrawLine($gridPen, $p, 0, $p, $H)
    $g.DrawLine($gridPen, 0, $p, $W, $p)
}
$gridPen.Dispose()

# Five parcel vertices (straight edges between consecutive points)
$pts = @(
    (New-Object System.Drawing.PointF 511.8, 345.8),
    (New-Object System.Drawing.PointF 963.5, 344.6),
    (New-Object System.Drawing.PointF 1255.0, 773.4),
    (New-Object System.Drawing.PointF 687.0, 1200.6),
    (New-Object System.Drawing.PointF 276.1, 976.0)
)
$poly = New-Object System.Drawing.Drawing2D.GraphicsPath
$poly.AddPolygon($pts)

# Closed red boundary, ISO long-dash-double-dot style
$redPen = New-Object System.Drawing.Pen ([System.Drawing.Color]::FromArgb(255, 252, 58, 40)), 30.0
$redPen.LineJoin = [System.Drawing.Drawing2D.LineJoin]::Round
$redPen.StartCap = [System.Drawing.Drawing2D.LineCap]::Round
$redPen.EndCap = [System.Drawing.Drawing2D.LineCap]::Round
$redPen.DashCap = [System.Drawing.Drawing2D.LineCap]::Round
$redPen.DashPattern = [single[]]@(5.0, 1.05, 0.001, 1.05, 0.001, 1.05)
$g.DrawPath($redPen, $poly)
$redPen.Dispose()

# White vertex dots
$white = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, 255, 255, 255))
$r = 18.5
foreach ($pt in $pts) {
    $g.FillEllipse($white, [single]($pt.X - $r), [single]($pt.Y - $r), [single](2 * $r), [single](2 * $r))
}

# Central "X,Y" text rendered from OFL Barlow Bold outlines
$pfc = New-Object System.Drawing.Text.PrivateFontCollection
$pfc.AddFontFile($fontPath)
$fam = $pfc.Families[0]
$fmt = [System.Drawing.StringFormat]::GenericTypographic.Clone()
$fmt.FormatFlags = $fmt.FormatFlags -bor [System.Drawing.StringFormatFlags]::NoWrap
$style = [int][System.Drawing.FontStyle]::Regular
$tp = New-Object System.Drawing.Drawing2D.GraphicsPath
$tp.AddString("X,Y", $fam, $style, 100, (New-Object System.Drawing.PointF 0, 0), $fmt)
$tb = $tp.GetBounds()
$cap = New-Object System.Drawing.Drawing2D.GraphicsPath
$cap.AddString("X", $fam, $style, 100, (New-Object System.Drawing.PointF 0, 0), $fmt)
$cb = $cap.GetBounds()
$targetW = 560.0
$em = 100.0 * $targetW / $tb.Width
$textPath = New-Object System.Drawing.Drawing2D.GraphicsPath
$textPath.AddString("X,Y", $fam, $style, [single]$em, (New-Object System.Drawing.PointF 0, 0), $fmt)
$b = $textPath.GetBounds()
$k = $b.Width / $tb.Width
$capTop = $cb.Top * $k; $capH = $cb.Height * $k
$dx = ($W - $b.Width) / 2 - $b.X
$dy = ($H - $capH) / 2 - $capTop
$m = New-Object System.Drawing.Drawing2D.Matrix
$m.Translate([single]$dx, [single]$dy)
$textPath.Transform($m)
$g.FillPath($white, $textPath)
$g.Dispose()
$bmp.Save($fullOut, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()

# Downscale to 512 x 512
$img = [System.Drawing.Image]::FromFile($fullOut)
$out = New-Object System.Drawing.Bitmap 512, 512
$g2 = [System.Drawing.Graphics]::FromImage($out)
$g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g2.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
$g2.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$g2.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
$g2.DrawImage($img, 0, 0, 512, 512)
$g2.Dispose()
$out.Save($finalOut, [System.Drawing.Imaging.ImageFormat]::Png)
$out.Dispose(); $img.Dispose()
Write-Output ('FONT=' + $fam.Name)
Write-Output ('TEXTWIN=' + [math]::Round($b.Width,1) + 'x' + [math]::Round($b.Height,1) + ' CAPH=' + [math]::Round($capH,1))
Write-Output 'FULL=build\xyocr-avatar-1536.png'
Write-Output 'FINAL=xyocr-avatar-512.png 512x512'
if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$logLine = '[' + (Get-Date).ToString('o') + '] LOGO_OK font=' + $fam.Name + ' full=build\xyocr-avatar-1536.png final=xyocr-avatar-512.png 512x512'
Add-Content -LiteralPath (Join-Path $logDir 'logo_build.log') -Value $logLine -Encoding UTF8

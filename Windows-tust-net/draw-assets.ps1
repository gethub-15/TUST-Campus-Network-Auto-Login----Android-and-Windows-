param([string]$CampusPhoto)
# Build-time only. Render at the target DPI with Windows Presentation Foundation.
# The GitHub mark is the GitHub Invertocat, used for the repository link only.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
$dest = Join-Path $PSScriptRoot 'assets/desktop'
[void][IO.Directory]::CreateDirectory($dest)
function Draw-Shape($path, $fill, $line=$null, $weight=1.6) {
    $pen=$null
    if ($line) {
        $pen=[Windows.Media.Pen]::new($line,$weight)
        $pen.StartLineCap='Round'
        $pen.EndLineCap='Round'
        $pen.LineJoin='Round'
    }
    $ctx.DrawGeometry($fill,$pen,[Windows.Media.Geometry]::Parse($path))
}
function Paint-Rect($x,$y,$w,$h,$fill,$r=0) {
    $ctx.DrawRoundedRectangle($fill,$null,[Windows.Rect]::new($x,$y,$w,$h),$r,$r)
}
function Paint-Circle($x,$y,$r,$fill) {
    $ctx.DrawEllipse($fill,$null,[Windows.Point]::new($x,$y),$r,$r)
}
function Save-Glyph($name,$w,$h,$factor,$render) {
    $visual=[Windows.Media.DrawingVisual]::new()
    $ctx=$visual.RenderOpen()
    $ctx.PushTransform([Windows.Media.ScaleTransform]::new($factor,$factor))
    & $render
    $ctx.Pop()
    $ctx.Close()
    $target=[Windows.Media.Imaging.RenderTargetBitmap]::new([math]::Ceiling($w*$factor),[math]::Ceiling($h*$factor),96,96,'Pbgra32')
    $target.Render($visual)
    $enc=[Windows.Media.Imaging.PngBitmapEncoder]::new()
    $enc.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($target))
    $stream=[IO.File]::Create((Join-Path $dest "$name.png"))
    try { $enc.Save($stream) } finally { $stream.Dispose() }
}
function Draw-Logo {
    $brush=[Windows.Media.LinearGradientBrush]::new([Windows.Media.Color]'#12C1AC',[Windows.Media.Color]'#00627F',[double]65)
    Paint-Rect 1 1 62 62 $brush 15
    Draw-Shape 'M14 21 Q32 5 50 21 M21 28 Q32 18 43 28' $null White 4.8
    Paint-Circle 32 33 3.2 White
    Draw-Shape 'M11 34 Q21 34 29.5 40.5 L29.5 52 Q22 46 11 46 Z' '#96F5E3'
    Draw-Shape 'M53 34 Q43 34 34.5 40.5 L34.5 52 Q42 46 53 46 Z' White
}
# The prebuilt banner is included in the source. Only regenerate on request.
if ($CampusPhoto) {
    $src=[Windows.Media.Imaging.BitmapFrame]::Create([uri](Resolve-Path -LiteralPath $CampusPhoto).Path)
    $width=640
    $height=[math]::Round($width*$src.PixelHeight/$src.PixelWidth)
    $v=[Windows.Media.DrawingVisual]::new()
    [Windows.Media.RenderOptions]::SetBitmapScalingMode($v,'HighQuality')
    $dc=$v.RenderOpen()
    $rect=[Windows.Rect]::new(0,0,$width,$height)
    $dc.DrawRectangle('#F2F6FA',$null,$rect)
    $dc.PushClip([Windows.Media.RectangleGeometry]::new($rect,26,26))
    $dc.DrawImage($src,$rect)
    $dc.Pop()
    $dc.Close()
    $render=[Windows.Media.Imaging.RenderTargetBitmap]::new($width,$height,96,96,'Pbgra32')
    $render.Render($v)
    $enc=[Windows.Media.Imaging.JpegBitmapEncoder]::new()
    $enc.QualityLevel=88
    $enc.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($render))
    $stream=[IO.File]::Create((Join-Path $dest "campus.jpg"))
    try { $enc.Save($stream) } finally { $stream.Dispose() }
}
$github='M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8Z'
$marks=@{
    wifi='M2 8 Q12 -1 22 8 M5.5 12 Q12 5.8 18.5 12 M9 16 Q12 13 15 16 M12 20 h.1'
    wired='M4 4 H20 V17 H16 V20 H8 V17 H4 Z M8 4 V9 M12 4 V9 M16 4 V9'
    refresh='M20 10 A8 8 0 0 0 6 7 L4 10 M4 5 V10 H9 M4 14 A8 8 0 0 0 18 17 L20 14 M20 19 V14 H15'
    eye='M2 12 Q12 -4 22 12 Q12 28 2 12Z M9 12 A3 3 0 1 1 15 12 A3 3 0 1 1 9 12'
    hidden='M2 10 Q12 23 22 10 M6 14 L4 17 M12 17 V20 M18 14 L20 17'
    down='M5 9 L12 16 L19 9'
    up='M5 15 L12 8 L19 15'
    check='M5 12 L10 17 L19 7'
    logout='M10 4 H5 Q3 4 3 6 V18 Q3 20 5 20 H10 M10 12 H21 M16 7 L21 12 L16 17'
}
foreach($dpi in 100,125,150,175,200) {
    $s=$dpi/100
    Save-Glyph "github$dpi" 16 16 ($s*1.375) {Draw-Shape $github '#23272D'}
    foreach($key in $marks.Keys) {
        $color=switch($key) {'wifi' {'White'} 'wired' {'#006F70'} 'refresh' {'#007776'} 'check' {'White'} default {'#53677D'}}
        Save-Glyph "$key$dpi" 24 24 ($s*0.75) { Draw-Shape $marks[$key] $null $color 2 }
    }
}
$sizes=16,20,24,32,40,48,64,128,256
$icon=[IO.BinaryWriter]::new([IO.File]::Create((Join-Path $dest 'tust.ico')))
try {
    $icon.Write([uint16]0); $icon.Write([uint16]1); $icon.Write([uint16]$sizes.Count)
    $offset=6+16*$sizes.Count
    $parts=foreach($px in $sizes) {
        Save-Glyph "logo$px" 64 64 ($px/64) {Draw-Logo}
        $data=[IO.File]::ReadAllBytes((Join-Path $dest "logo$px.png"))
        $icon.Write([byte]($px%256)); $icon.Write([byte]($px%256))
        $icon.Write([uint16]0); $icon.Write([uint16]1); $icon.Write([uint16]32)
        $icon.Write([int]$data.Length); $icon.Write([int]$offset)
        $offset+=$data.Length
        ,$data
    }
    foreach($part in $parts){$icon.Write([byte[]]$part)}
} finally {$icon.Dispose()}



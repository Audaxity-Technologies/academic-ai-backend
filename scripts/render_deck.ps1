# Export every slide of a .pptx to PNG through Microsoft PowerPoint itself.
#
# Visual QA has to look at what a teacher's PowerPoint actually draws, not at what
# python-pptx believes it wrote: font substitution, autofit, clipping and image scaling
# only show up in a real renderer. Used by scripts/deck_qa.py.
#
# Usage: render_deck.ps1 -Deck <path.pptx> -Out <directory> [-Width 1600]
param(
    [Parameter(Mandatory = $true)][string]$Deck,
    [Parameter(Mandatory = $true)][string]$Out,
    [int]$Width = 1600
)
$ErrorActionPreference = "Stop"
$deckPath = (Resolve-Path $Deck).Path
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$outPath = (Resolve-Path $Out).Path
$height = [int]($Width * 9 / 16)

$app = New-Object -ComObject PowerPoint.Application
try {
    # ReadOnly, Untitled, no window: never modifies the deck being inspected.
    $presentation = $app.Presentations.Open($deckPath, $true, $true, $false)
    try {
        $count = $presentation.Slides.Count
        for ($i = 1; $i -le $count; $i++) {
            $file = Join-Path $outPath ("slide-{0:D2}.png" -f $i)
            $presentation.Slides.Item($i).Export($file, "PNG", $Width, $height)
        }
        Write-Output "exported $count"
    } finally {
        $presentation.Close()
    }
} finally {
    $app.Quit()
    [System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) | Out-Null
}

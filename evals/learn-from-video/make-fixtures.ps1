# Generate the three evals.json inputs outside the repo. Requires Windows speech
# synthesis (English), Arial and ffmpeg with drawtext. Pass only the prompts and
# MP4s to the model. Keep answers and evaluation criteria out of its context.
param([Parameter(Mandatory)][string] $OutputDirectory)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$directory = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$font = "$env:WINDIR/Fonts/arial.ttf".Replace('\','/').Replace(':','\:')

function New-LabelFilter($Text, $Y, $Start, $End, $Color = 'white', $Size = 44) {
    "drawtext=fontfile='$font':text='$Text':fontcolor=${Color}:fontsize=${Size}:x=60:y=${Y}:enable='gte(t,$Start)*lt(t,$End)'"
}

function New-LectureFixture($Name, $Duration, $Rate, $Speech, $Labels, $Encoder = @('-g', '10', '-preset', 'veryfast')) {
    $inputs = @('-f','lavfi','-i',"color=c=0x142838:s=1280x720:r=${Rate}:d=$Duration")
    $wavs = @()
    $mix = @()
    $tracks = @()
    $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $voice.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::NotSet,
            [System.Speech.Synthesis.VoiceAge]::NotSet, 0, [cultureinfo]'en-US')
        foreach ($line in $Speech.GetEnumerator()) {
            $id = $mix.Count + 1
            $wav = Join-Path $directory "$Name-$id.wav"
            $wavs += $wav
            $voice.SetOutputToWaveFile($wav)
            $voice.Speak($line.Value)
            $voice.SetOutputToNull()
            $inputs += '-i', $wav
            $mix += "[${id}:a]adelay=$($line.Key):all=1[a$id]"
            $tracks += "[a$id]"
        }
        $mix += ($tracks -join '') + "amix=inputs=$($tracks.Count):normalize=0,apad=whole_dur=$Duration[out]"
        ffmpeg -nostdin -v error -n @inputs -filter_complex ($mix -join ';') -map 0:v -map '[out]' `
            -vf ($Labels -join ',') -c:v libx264 @Encoder -crf 19 -pix_fmt yuv420p `
            -c:a aac -t $Duration -movflags +faststart (Join-Path $directory "$Name.mp4")
        if ($LASTEXITCODE) { throw "Could not generate $Name" }
    } finally {
        $voice.Dispose()
        foreach ($file in $wavs) {
            if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
        }
    }
}

New-LectureFixture sample 29 10 ([ordered]@{
    '0' = 'We compare two packing stations. The handles at Birch were moved closer. Read this as time per parcel. Cedar takes ninety seconds, while Birch takes fifty. That proves the new layout made us faster. Both clocks started after setup. Watch what happens when a parcel needs a second pass.'
}) @(
    New-LabelFilter 'Parcel timing   /   one shift' 60 0 17 '0xA6E4FF' 54
    New-LabelFilter 'Station          Crew               Seconds per parcel' 200 0 17
    New-LabelFilter 'Cedar             Trainees                    90' 290 0 17
    New-LabelFilter 'Birch              Experts                      15' 380 0 17
    New-LabelFilter 'Measure from first scan to seal' 540 0 17 '0x99EEBB'
    New-LabelFilter 'Second pass    /    Parcel 53' 60 17 29 '0xA6E4FF' 54
    New-LabelFilter 'Scanner   >   event history' 210 17 29
    New-LabelFilter 'First scan   /   clock running' 360 17 23.3
    New-LabelFilter 'RETRY   /   keep original start' 360 23.3 23.8 yellow
    New-LabelFilter 'Seal complete   /   clock stopped' 360 23.8 29 '0x99EEBB'
    New-LabelFilter 'Count as one parcel' 510 25 29
) -Encoder @()

New-LectureFixture workshop 1380 1 ([ordered]@{
    '1320000' = 'This is the dispatch desk. Here a lower score goes first. It feels backwards if you are used to the highest score winning. If scores tie, the earlier arrival wins. Before reading the dispatch log, try to order the three tickets yourself.'
    '1344500' = 'If arrival times also match, pause for a manual review.'
}) @(
    New-LabelFilter 'Archive' 120 0 1320
    New-LabelFilter 'Workshop   /   Reading the queue' 60 1320 1350 '0x99EEBB'
    New-LabelFilter 'Ticket       Score        Arrival' 190 1320 1350
    New-LabelFilter '    J                8              11.04 am' 290 1320 1350
    New-LabelFilter '    K               6              11.02 am' 370 1320 1350
    New-LabelFilter '    L                6              11.01 am' 450 1320 1350
    New-LabelFilter 'Dispatch log    /    L   >   K   >   J' 565 1335 1350 '0xA6E4FF'
    New-LabelFilter 'Archive' 120 1350 1380
)

New-LectureFixture studio 39 5 ([ordered]@{
    '0' = 'Look at room A in this booking report. We need to decide whether the studio has space for another class. Which number would you put at the bottom of the fraction?'
    '15000' = 'Dividing by reservations tells you about attendance among the people who booked. To measure seat use, divide check ins by the number of seats. We had no walk ins.'
    '30000' = 'Try room B. Compare both rates to room A before recommending an action.'
}) @(
    New-LabelFilter 'Studio booking   /   seat use' 64 0 39 '0x99EEBB' 54
    New-LabelFilter 'Reserved        18' 204 0 15
    New-LabelFilter 'Checked in     12' 309 0 15
    New-LabelFilter 'Capacity        24' 414 0 15
    New-LabelFilter 'Room A' 204 15 30
    New-LabelFilter 'Attendance rate       12 of 18     =    67 percent' 309 15 30
    New-LabelFilter 'Seat use                    12 of 24     =    50 percent' 414 15 30
    New-LabelFilter 'Room B     /     evening' 204 30 39
    New-LabelFilter 'Reserved        30' 300 30 39
    New-LabelFilter 'Checked in     20' 390 30 39
    New-LabelFilter 'Capacity         25' 480 30 39
    New-LabelFilter 'Correction   /   room B capacity is 40' 584 37 39 yellow
)

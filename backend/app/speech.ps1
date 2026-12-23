param([string]$Grammar64)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$dictation = $Grammar64 -eq 'dictate'
$culture = [Globalization.CultureInfo]::GetCultureInfo('zh-CN')
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($culture)
$memory = [IO.MemoryStream]::new()
try {
    if ($dictation) {
        $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    } else {
        $phrases = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Grammar64)).Split('|')
        $builder = [System.Speech.Recognition.GrammarBuilder]::new()
        $builder.Culture = $culture
        $builder.Append([System.Speech.Recognition.Choices]::new([string[]]$phrases))
        $engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
    }
    [Console]::OpenStandardInput().CopyTo($memory)
    $memory.Position = 0
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,16,1)
    $engine.SetInputToAudioStream($memory,$format)
    $engine.InitialSilenceTimeout = [TimeSpan]::FromSeconds(5)
    $result = $engine.Recognize()
    if ($dictation -and $result -and $result.Text) {
        $prefix = if ($result.Confidence -lt 0.75) { 'review:' } else { 'text:' }
        [Console]::Write($prefix + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($result.Text)))
    } elseif ($result -and $result.Confidence -ge 0.75) {
        [Console]::Write([Array]::IndexOf($phrases,$result.Text))
    } elseif ($result) {
        [Console]::Write('weak')
    } else {
        [Console]::Write('no_match')
    }
} finally {
    $engine.Dispose()
    $memory.Dispose()
}

const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const scripts = ['data.js', 'music-covers.js'].map(name => fs.readFileSync(path.join(__dirname, '..', name), 'utf8')).join('\n');

function app(overrides = {}) {
    const ctx = vm.createContext({
        URL, URLSearchParams, AbortSignal, crypto: globalThis.crypto, console, setTimeout, clearTimeout,
        localStorage: { getItem: () => '' }, ...overrides
    });
    vm.runInContext(scripts, ctx);
    return ctx;
}
const id = 'abcdefghI-1';
const apple = { kind: 'song', trackName: 'Song', artistName: 'Performer', artworkUrl100: 'https://example.com/100x100bb.jpg' };

test('Apple requires the entire title and credited artist, including versions', () => {
    const a = app();
    assert.ok(a.appleSongMatches(apple, 'song', 'performer'));
    for (const [title, artist] of [['song', 'perform'], ['song', 'cover artist'], ['song live', 'performer'], ['so', 'performer']]) {
        assert.equal(a.appleSongMatches(apple, title, artist), false);
    }
    assert.equal(a.coverTitle('Ｓｏｎｇ 【Official Music Video】.flac'), 'song');
    assert.notEqual(a.coverTitle('Song (instrumental)'), a.coverTitle('Song'));
});

test('YouTube requires a matching channel or an explicit cover credit', () => {
    const a = app();
    assert.ok(a.youtubePerformanceMatches('King Gnu - 逆夢', 'King Gnu official YouTube channel', '逆夢', 'king gnu'));
    assert.ok(a.youtubePerformanceMatches('Song (Covered by Performer)', 'Music Showcase', 'song cover', 'performer'));
    assert.equal(a.youtubePerformanceMatches('Song', 'Original Singer', 'song', 'performer'), false);
    assert.equal(a.youtubePerformanceMatches('Performer - Song', 'Reaction Channel', 'song', 'performer'), false);
    assert.equal(a.youtubePerformanceMatches('Song (cover by Performer) reaction', 'Performer', 'song', 'performer'), false);
    assert.equal(a.youtubePerformanceMatches('Song live', 'Performer', 'song', 'performer'), false);
});

test('supplied source and yt-dlp ID bypass metadata search even with an unknown artist', async () => {
    const a = app();
    assert.equal(a.youtubeSourceId('https://music.youtube.com/watch?v=' + id), id);
    assert.equal(a.youtubeSourceId('https://youtu.be/' + id + '?t=60'), id);
    assert.equal(a.youtubeSourceId('https://youtube.com.fake/watch?v=' + id), '');
    assert.equal(a.filenameVideoId('Track [' + id + '].flac.mp3'), id);
    let urls;
    a.saveFirstCover = async values => { urls = [...values]; return 'stored'; };
    assert.equal(await a.fetchCoverArt('Renamed', 'Unknown Artist', id), 'stored');
    assert.equal(await a.fetchCoverArt('Track [' + id + '].mp3', ''), 'stored');
    assert.ok(urls.every(url => url.includes('/' + id + '/')));
    a.saveFirstCover = async () => '';
    await assert.rejects(a.fetchCoverArt('Song', 'Performer', id), /source video/);
});

test('a precise archive match needs no external search', async () => {
    const a = app({ YOUTUBE_CHANNELS: [{ name: 'Performer', videos: [{ title: 'Song', thumbnailPath: '/thumb.jpg' }] }],
        resolveVideoMediaUrl: value => 'https://archive.test' + value });
    a.saveFirstCover = async ([url]) => url;
    assert.equal(await a.fetchCoverArt('Performer - Song.mp3', 'Performer'), 'https://archive.test/thumb.jpg');
});

test('a recording-linked YouTube performance is found after Apple rejects the wrong artist', async () => {
    const a = app();
    a.requestItunesSearch = async () => ({ results: [{ ...apple, artistName: 'Original Singer' }] });
    a.musicBrainzRecording = async resource => resource
        ? { relations: [{ url: { resource: 'https://youtu.be/' + id } }] }
        : { recordings: [{ id: 'recording-id', title: 'Song', 'artist-credit': [{ name: 'Performer' }] }] };
    a.saveFirstCover = async ([url]) => url;
    assert.equal(await a.fetchCoverArt('Song', 'Performer'), 'https://i.ytimg.com/vi/' + id + '/maxresdefault.jpg');
});

test('global YouTube search skips ambiguous and unrelated results', async () => {
    const snippet = { channelTitle: 'Performer', title: 'Song' };
    const items = [{ snippet, id: { videoId: id } }];
    const a = app({ fetch: async () => ({ ok: true, json: async () => ({ items }) }) });
    a.decodeYoutubeText = value => value;
    assert.equal((await a.searchYoutubeCover('song', 'performer', 'Song Performer', 'test')).length, 2);
    items.push({ snippet, id: { videoId: 'another_VID' } });
    assert.equal((await a.searchYoutubeCover('song', 'performer', 'Song Performer', 'test')).length, 0);
});

test('stores the image bytes, uses the R2 URL, and propagates storage failure', async () => {
    const blob = new Blob(['cover image bytes'], { type: 'image/jpeg' });
    let fileName;
    const a = app({ fetch: async (url, options) => {
        if (url === 'https://art.test/image') return new Response(blob);
        if (options.method === 'HEAD') return new Response();
        if (options.method === 'POST') {
            fileName = JSON.parse(options.body).fileName;
            return Response.json({ uploadUrl: 'https://signed.test/put', publicFileUrl: 'https://media.test/' + fileName });
        }
        assert.equal(options.method, 'PUT');
        assert.equal(await options.body.text(), await blob.text());
        return new Response();
    }, createImageBitmap: async () => ({ width: 600, height: 600, close() {} }) });
    const url = await a.saveFirstCover(['https://art.test/image']);
    assert.match(fileName, /^cover-[a-f0-9]{64}\.jpg$/);
    assert.equal(url, 'https://media.test/' + fileName);
    assert.equal(a.trackNeedsCoverRefresh({ coverUrl: url }), false);
    for (const legacy of [null, 'local-placeholder', apple.artworkUrl100]) {
        assert.equal(a.trackNeedsCoverRefresh({ coverUrl: legacy }), true);
    }
    a.uploadMusicObject = async () => { throw new Error('storage unavailable'); };
    assert.equal(await a.saveFirstCover(['https://art.test/image'], url), url);
    await assert.rejects(a.saveFirstCover(['https://art.test/image']), /storage unavailable/);
});

test('upload saves artwork for the file ID even when the admin renames the track', async () => {
    const fields = { uploadFileInput: { files: [{ name: 'Song [' + id + '].mp3', type: 'audio/mpeg' }] },
        uploadTrackName: { value: 'Renamed' }, uploadArtistName: { value: 'Performer' },
        uploadGenre: { value: 'Other' }, uploadCoverSource: { value: '' }, startUploadBtn: {}, uploadStatus: { style: {} } };
    let metadata;
    const a = app({ document: { getElementById: name => fields[name] }, setTimeout: () => {},
        databases: { createDocument: async (...args) => { metadata = args.at(-1); } },
        DATABASE_ID: 'db', COLLECTION_ID: 'tracks', ID: { unique: () => 'track-id' } });
    a.uploadMusicObject = async () => 'https://r2.test/audio';
    a.fetchCoverArt = async (track, artist, source) => {
        assert.equal(track, 'Renamed');
        assert.equal(source, id);
        return 'https://r2.test/cover';
    };
    await a.triggerUpload();
    assert.equal(metadata.coverUrl, 'https://r2.test/cover');
    assert.equal(metadata.fileUrl, 'https://r2.test/audio');
});

test('bulk migration leaves existing artwork intact when lookup or storage fails', async () => {
    let writes = 0;
    const tracks = [{ id: 'a', name: 'Song', artist: 'Artist', coverUrl: apple.artworkUrl100 },
        { id: 'b', name: 'Other', artist: 'Artist', coverUrl: 'local-placeholder' }];
    const status = { style: {} };
    const a = app({ currentUserRole: 'admin', allTracks: tracks,
        document: { getElementById: () => status }, databases: { updateDocument: () => { writes++; } },
        console: { warn() {} } });
    a.fetchCoverArt = async title => { if (title === 'Song') return ''; throw new Error('R2 failed'); };
    await a.refreshMissingCovers();
    assert.equal(writes, 0);
    assert.equal(tracks[0].coverUrl, apple.artworkUrl100);
    assert.match(status.innerText, /1 without a match.*1 failed/);
});

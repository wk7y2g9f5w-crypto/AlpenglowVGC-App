import 'package:flutter/material.dart';

import '../models/models.dart';
import '../services/api_client.dart';
import '../services/auth.dart';
import '../widgets/common.dart';

/// Crew-only screen for creating a tournament from the app.
///
/// Mirrors `/tournament create`: course picker with official Golf+ pars,
/// format, holes, date range, tee/pin/wind/green settings, description.
/// Pars auto-fill from the course database server-side for known courses.
class CreateTournamentScreen extends StatefulWidget {
  final AuthService auth;
  final SettingsService settings;

  /// League the Home switcher had selected (the picker's starting value).
  final String initialLeague;

  const CreateTournamentScreen(
      {super.key,
      required this.auth,
      required this.settings,
      this.initialLeague = 'protour'});

  @override
  State<CreateTournamentScreen> createState() => _CreateTournamentScreenState();
}

class _RoundSettings {
  String tee;
  String pin;
  String wind;
  DateTime? start;
  DateTime? end;
  bool datesCustom = false;
  // Per-round course: starts as a copy of the tournament course and
  // follows it until the user picks a different one for this round.
  String? courseName;
  bool courseCustom = false;
  // Per-round scoring format (Mixed tournaments): 'scramble' = the team
  // shares one card; 'strokeplay' = each member plays their own card
  // and the round's team score is the sum.
  String format;
  _RoundSettings(
      {this.format = 'scramble',
      this.tee = 'middle',
      this.pin = 'white',
      this.wind = 'moderate',
      this.courseName});
}

class _CreateTournamentScreenState extends State<CreateTournamentScreen> {
  final _formKey = GlobalKey<FormState>();
  final _nameCtrl = TextEditingController();
  final _descCtrl = TextEditingController();
  // Purse in credits (Cayden 2026-12-09): blank = no purse.
  final _purseCtrl = TextEditingController();

  List<GolfCourse> _courses = [];
  bool _loadingCourses = true;
  bool _submitting = false;

  // Season pick (side-by-side seasons): null = counts for no season.
  // Only seasons in the picked league can take this tournament.
  List<Season> _allSeasons = [];
  List<Season> _activeSeasons = [];
  int? _seasonId;

  String _league = 'protour';
  String _format = 'stroke';
  // Team-scoring choice for GGA Teams events ('cumulative' is the only
  // mode for now); sent only when the event needs it.
  String _teamScoring = 'cumulative';
  int _holes = 18;
  GolfCourse? _course;
  DateTime? _startDate;
  DateTime? _endDate;
  String _teePosition = 'middle';
  String _pinPosition = 'white';
  String _windStrength = 'moderate';
  String _greenSpeed = 'pro';
  int _numRounds = 1;
  List<_RoundSettings> _roundSettings = [_RoundSettings()];

  ApiClient get _api => ApiClient(
      baseUrl: widget.settings.baseUrl, token: widget.auth.token ?? '');

  static const _formats = {
    'stroke': 'Stroke play',
    'match': 'Match play',
    'best_ball': 'Best ball',
    'alt_shot': 'Alternate shot',
    'scramble': 'Scramble',
    'mixed': 'Mixed (per-round)',
  };

  /// True when this event needs a team-scoring choice — mirrors the
  /// API rule: GGA Teams + (Mixed format or multi-round).
  bool get _needsTeamScoring =>
      _league == 'gga_teams' && (_format == 'mixed' || _numRounds > 1);

  /// The round format that matches the tournament format: a stroke
  /// tournament's rounds are strokeplay rounds, a scramble tournament's
  /// rounds are scramble rounds; Mixed rounds default to scramble and
  /// the user picks each one.
  String get _roundFormatDefault =>
      _format == 'stroke' ? 'strokeplay' : 'scramble';

  /// True when the setup shows a Format picker per round: GGA Teams
  /// multi-round events (scramble / stroke play / mixed). The pickers
  /// appear as soon as there are multiple rounds — the submit derives
  /// Mixed when the rounds differ, so nobody has to pick Mixed first.
  bool get _showRoundFormats =>
      _league == 'gga_teams' &&
      _numRounds > 1 &&
      (_format == 'scramble' || _format == 'stroke' || _format == 'mixed');

  /// Points every round's format at the tournament format (see
  /// _roundFormatDefault) — used when the format or league changes, so
  /// the pickers never show a format the tournament doesn't play.
  void _resetRoundFormats() {
    for (final rs in _roundSettings) {
      rs.format = _roundFormatDefault;
    }
  }
  static const _tees = {'front': 'Front', 'middle': 'Middle', 'back': 'Back'};
  static const _pins = {'black': 'Black', 'white': 'White', 'red': 'Red'};
  static const _winds = {'low': 'Low', 'moderate': 'Moderate', 'severe': 'Severe'};
  static const _greens = {'veryfast': 'Very Fast', 'pro': 'Pro'};

  @override
  void initState() {
    super.initState();
    _league = leagueCodes.contains(widget.initialLeague)
        ? widget.initialLeague
        : 'protour';
    _loadCourses();
    _loadSeasons();
  }

  Future<void> _loadSeasons() async {
    try {
      final seasons = await _api.listSeasons();
      if (!mounted) return;
      final active = seasons.where((s) => s.isActive).toList();
      setState(() {
        _allSeasons = active;
        _applyLeague();
      });
    } catch (e) {
      // Seasons are best-effort here: on failure the picker just shows
      // the no-season warning and creation still works.
      if (mounted) setState(() => _allSeasons = []);
    }
  }

  /// Narrow the season picker to this league's seasons. A season pick
  /// from another league is dropped (it could never take this
  /// tournament); exactly one season in the league preselects it.
  void _applyLeague() {
    _activeSeasons =
        _allSeasons.where((s) => s.league == _league).toList();
    _seasonId = _activeSeasons.length == 1 ? _activeSeasons.first.id : null;
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    _descCtrl.dispose();
    _purseCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadCourses() async {
    try {
      final courses = await _api.getCourses();
      if (mounted) {
        setState(() {
          _courses = courses;
          _loadingCourses = false;
        });
      }
    } on ApiException catch (e) {
      if (mounted) {
        setState(() => _loadingCourses = false);
        showSnack(context, friendlyApiMessage(e), error: true);
      }
    } catch (e) {
      if (mounted) {
        setState(() => _loadingCourses = false);
        showSnack(context, 'Could not load courses: $e', error: true);
      }
    }
  }

  Future<void> _pickDate(bool isStart) async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: (isStart ? _startDate : _endDate) ?? now,
      firstDate: DateTime(now.year - 1),
      lastDate: DateTime(now.year + 2),
    );
    if (picked != null) {
      setState(() {
        if (isStart) {
          _startDate = picked;
        } else {
          _endDate = picked;
        }
        _applyDefaultRoundDates();
      });
    }
  }

  Future<void> _pickRoundDate(int i, bool isStart) async {
    final now = DateTime.now();
    final rs = _roundSettings[i];
    final picked = await showDatePicker(
      context: context,
      initialDate: (isStart ? rs.start : rs.end) ??
          _startDate ??
          _endDate ??
          now,
      firstDate: DateTime(now.year - 1),
      lastDate: DateTime(now.year + 2),
    );
    if (picked != null) {
      setState(() {
        if (isStart) {
          rs.start = picked;
        } else {
          rs.end = picked;
        }
        rs.datesCustom = true;
      });
    }
  }

  String _dateLabel(DateTime? d) {
    if (d == null) return 'Select date';
    const months = [
      'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
      'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'
    ];
    return '${months[d.month - 1]} ${d.day}, ${d.year}';
  }

  String _iso(DateTime d) =>
      '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  /// Evenly splits the inclusive overall date range across [n] rounds,
  /// mirroring the server default so the app shows the same windows the
  /// backend would assign.
  List<(DateTime, DateTime)> _splitRange(int n) {
    if (_startDate == null || _endDate == null) return [];
    var s = _startDate!;
    var e = _endDate!;
    if (e.isBefore(s)) return [];
    final total = e.difference(s).inDays + 1;
    final base = total ~/ n;
    final extra = total % n;
    final out = <(DateTime, DateTime)>[];
    var cursor = s;
    for (var i = 0; i < n; i++) {
      final days = base + (i < extra ? 1 : 0);
      final rend = cursor.add(Duration(days: days - 1));
      out.add((cursor, rend.isAfter(e) ? e : rend));
      cursor = cursor.add(Duration(days: days));
    }
    return out;
  }

  /// Applies the even split to any round whose dates the user hasn't
  /// customized (after the overall dates or the round count change).
  void _applyDefaultRoundDates() {
    final split = _splitRange(_numRounds);
    if (split.isEmpty) return;
    for (var i = 0; i < _numRounds; i++) {
      final rs = _roundSettings[i];
      if (!rs.datesCustom) {
        rs.start = split[i].$1;
        rs.end = split[i].$2;
      }
    }
  }

  /// Points every round the user hasn't given its own course at the
  /// tournament course (after the tournament course changes).
  void _applyDefaultRoundCourses() {
    for (final rs in _roundSettings) {
      if (!rs.courseCustom) rs.courseName = _course?.name;
    }
  }

  void _setNumRounds(int n) {
    setState(() {
      if (n > _numRounds) {
        // New rounds start from the base settings — tune each below.
        for (var i = _numRounds; i < n; i++) {
          _roundSettings.add(_RoundSettings(
              format: _roundFormatDefault,
              tee: _teePosition,
              pin: _pinPosition,
              wind: _windStrength,
              courseName: _course?.name));
        }
      } else {
        _roundSettings = _roundSettings.sublist(0, n);
      }
      _numRounds = n;
      if (n > 1) _holes = 18; // multi-round is 18 holes per round
      _applyDefaultRoundDates();
    });
  }

  void _setFormat(String v) {
    setState(() {
      _format = v;
      if (v == 'match' && _numRounds > 1) _setNumRounds(1);
      _resetRoundFormats();
    });
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    if (_course == null) {
      showSnack(context, 'Pick a course.', error: true);
      return;
    }
    if (_course!.isNineHoleOnly && _holes != 9) {
      showSnack(context,
          '${_course!.name} is a 9-hole course — set the tournament '
          'to 9 holes.',
          error: true);
      return;
    }
    if (_startDate == null || _endDate == null) {
      showSnack(context, 'Pick a start and end date.', error: true);
      return;
    }
    if (_endDate!.isBefore(_startDate!)) {
      showSnack(context, 'The end date can\'t be before the start date.',
          error: true);
      return;
    }
    // Round windows must sit inside the tournament window, end >= start.
    for (var i = 0; i < _numRounds; i++) {
      final rs = _roundSettings[i];
      if (rs.start != null && rs.end != null && rs.end!.isBefore(rs.start!)) {
        showSnack(context,
            'Round ${i + 1}: the end date can\'t be before its start date.',
            error: true);
        return;
      }
      if (rs.start != null && rs.start!.isBefore(_startDate!)) {
        showSnack(context,
            'Round ${i + 1} starts before the tournament starts.',
            error: true);
        return;
      }
      if (rs.end != null && rs.end!.isAfter(_endDate!)) {
        showSnack(context, 'Round ${i + 1} ends after the tournament ends.',
            error: true);
        return;
      }
    }
    setState(() => _submitting = true);
    try {
      // Per-round formats (GGA Teams multi-round): when the picked
      // round formats differ, the tournament is Mixed — derive it here
      // so the user never has to pick Mixed first. Uniform rounds keep
      // the tournament format and need no per-round formats.
      final roundFormats = _showRoundFormats
          ? _roundSettings.map((rs) => rs.format).toList()
          : null;
      final formatsDiffer =
          roundFormats != null && roundFormats.toSet().length > 1;
      final submitFormat = formatsDiffer ? 'mixed' : _format;
      final rounds = List.generate(
          _numRounds,
          (i) => {
                'tee_position': _roundSettings[i].tee,
                'pin_position': _roundSettings[i].pin,
                'wind_strength': _roundSettings[i].wind,
                // Mixed tournaments carry a format per round.
                if (submitFormat == 'mixed')
                  'format': _roundSettings[i].format,
                // Always send the round's course: rounds the user
                // didn't customize carry the tournament course.
                'course':
                    _roundSettings[i].courseName ?? _course!.name,
                if (_roundSettings[i].start != null)
                  'start_date': _iso(_roundSettings[i].start!),
                if (_roundSettings[i].end != null)
                  'end_date': _iso(_roundSettings[i].end!),
              });
      await _api.createTournament(
        name: _nameCtrl.text.trim(),
        format: submitFormat,
        league: _league,
        holes: _holes,
        course: _course!.name,
        startDate: _iso(_startDate!),
        endDate: _iso(_endDate!),
        teePosition: _teePosition,
        pinPosition: _pinPosition,
        windStrength: _windStrength,
        greenSpeed: _greenSpeed,
        description:
            _descCtrl.text.trim().isEmpty ? null : _descCtrl.text.trim(),
        rounds: rounds,
        seasonId: _seasonId,
        teamScoring: _needsTeamScoring ? _teamScoring : null,
        purse: _purseCtrl.text.trim().isEmpty
            ? null
            : int.tryParse(_purseCtrl.text.trim()),
      );
      if (mounted) {
        showSnack(context, 'Tournament created.');
        Navigator.of(context).pop(true);
      }
    } on ApiException catch (e) {
      if (mounted) showSnack(context, friendlyApiMessage(e), error: true);
    } catch (e) {
      if (mounted) showSnack(context, 'Create failed: $e', error: true);
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  /// Per-round tee/pin/wind/date card shown when the tournament has 2-5 rounds.
  Widget _roundCard(int i) {
    final rs = _roundSettings[i];
    DropdownButtonFormField<String> field(
        String label, String value, Map<String, String> options,
        void Function(String) onChanged) {
      return DropdownButtonFormField<String>(
        initialValue: value,
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
          isDense: true,
        ),
        items: options.entries
            .map((e) =>
                DropdownMenuItem(value: e.key, child: Text(e.value)))
            .toList(),
        onChanged: (v) {
          if (v != null) setState(() => onChanged(v));
        },
      );
    }

    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Round ${i + 1}',
                style:
                    const TextStyle(fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            DropdownButtonFormField<String>(
              // Keyed on the effective value: a non-custom round's
              // course follows the tournament course, and the key
              // forces the field to show the new value when it does.
              key: ValueKey(
                  'round-course-$i-${rs.courseName ?? _course?.name}'),
              initialValue: rs.courseName ?? _course?.name,
              decoration: const InputDecoration(
                labelText: 'Course',
                border: OutlineInputBorder(),
                isDense: true,
              ),
              isExpanded: true,
              items: _courses
                  .map((c) => DropdownMenuItem(
                        value: c.name,
                        child: Text(c.name,
                            overflow: TextOverflow.ellipsis),
                      ))
                  .toList(),
              onChanged: (v) {
                if (v != null) {
                  setState(() {
                    rs.courseName = v;
                    rs.courseCustom = true;
                  });
                }
              },
            ),
            const SizedBox(height: 8),
            if (_showRoundFormats) ...[
              field('Format', rs.format, roundFormatLabels,
                  (v) => rs.format = v),
              const SizedBox(height: 8),
            ],
            Row(
              children: [
                Expanded(
                    child: field('Tees', rs.tee, _tees,
                        (v) => rs.tee = v)),
                const SizedBox(width: 8),
                Expanded(
                    child: field('Pins', rs.pin, _pins,
                        (v) => rs.pin = v)),
                const SizedBox(width: 8),
                Expanded(
                    child: field('Wind', rs.wind, _winds,
                        (v) => rs.wind = v)),
              ],
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    onPressed: () => _pickRoundDate(i, true),
                    child: Text(
                      rs.start != null
                          ? 'Starts ${_dateLabel(rs.start)}'
                          : 'Round start',
                      style: const TextStyle(fontSize: 12),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton(
                    onPressed: () => _pickRoundDate(i, false),
                    child: Text(
                      rs.end != null
                          ? 'Ends ${_dateLabel(rs.end)}'
                          : 'Round end',
                      style: const TextStyle(fontSize: 12),
                    ),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {    return Scaffold(
      appBar: AppBar(title: const Text('New tournament')),
      body: _loadingCourses
          ? const Center(child: CircularProgressIndicator())
          : Form(
              key: _formKey,
              child: ListView(
                padding: const EdgeInsets.all(16),
                children: [
                  TextFormField(
                    controller: _nameCtrl,
                    decoration: const InputDecoration(
                      labelText: 'Tournament name',
                      border: OutlineInputBorder(),
                    ),
                    validator: (v) => (v == null || v.trim().isEmpty)
                        ? 'Give it a name'
                        : null,
                  ),
                  const SizedBox(height: 12),
                  DropdownButtonFormField<String>(
                    initialValue: _league,
                    decoration: const InputDecoration(
                      labelText: 'League',
                      border: OutlineInputBorder(),
                    ),
                    items: leagueCodes
                        .map((code) => DropdownMenuItem(
                            value: code, child: Text(leagueLabels[code]!)))
                        .toList(),
                    onChanged: (v) {
                      if (v == null) return;
                      setState(() {
                        _league = v;
                        _applyLeague();
                        // Mixed format and team scoring only exist in
                        // the GGA Teams league — leaving it resets both.
                        if (_league != 'gga_teams' && _format == 'mixed') {
                          _format = 'stroke';
                        }
                        _resetRoundFormats();
                      });
                    },
                  ),
                  const SizedBox(height: 12),
                  DropdownButtonFormField<String>(
                    // Keyed on the league: leaving GGA Teams resets
                    // Mixed back to Stroke play, and the field must
                    // show the new value (initialValue alone won't).
                    key: ValueKey('format-$_league'),
                    initialValue: _format,
                    decoration: const InputDecoration(
                      labelText: 'Format',
                      border: OutlineInputBorder(),
                    ),
                    items: _formats.entries
                        .where((e) =>
                            e.key != 'mixed' || _league == 'gga_teams')
                        .map((e) => DropdownMenuItem(
                            value: e.key, child: Text(e.value)))
                        .toList(),
                    onChanged: (v) =>
                        _setFormat(v ?? 'stroke'),
                  ),
                  if (_needsTeamScoring) ...[
                    const SizedBox(height: 12),
                    DropdownButtonFormField<String>(
                      initialValue: _teamScoring,
                      decoration: const InputDecoration(
                        labelText: 'Team scoring',
                        border: OutlineInputBorder(),
                        helperText:
                            'How the round scores combine into the team total',
                      ),
                      items: teamScoringCodes
                          .map((code) => DropdownMenuItem(
                              value: code,
                              child: Text(teamScoringLabels[code]!)))
                          .toList(),
                      onChanged: (v) {
                        if (v != null) {
                          setState(() => _teamScoring = v);
                        }
                      },
                    ),
                  ],
                  if (_format == 'mixed' && _numRounds == 1) ...[
                    const SizedBox(height: 12),
                    DropdownButtonFormField<String>(
                      initialValue: _roundSettings.first.format,
                      decoration: const InputDecoration(
                        labelText: 'Round 1 format',
                        border: OutlineInputBorder(),
                        helperText:
                            'Scramble shares one team card; Strokeplay sums '
                            'each member\'s own card',
                      ),
                      items: roundFormatCodes
                          .map((code) => DropdownMenuItem(
                              value: code,
                              child: Text(roundFormatLabels[code]!)))
                          .toList(),
                      onChanged: (v) {
                        if (v != null) {
                          setState(() => _roundSettings.first.format = v);
                        }
                      },
                    ),
                  ],
                  const SizedBox(height: 12),
                  TextFormField(
                    controller: _purseCtrl,
                    keyboardType: TextInputType.number,
                    decoration: const InputDecoration(
                      labelText: 'Purse (credits)',
                      border: OutlineInputBorder(),
                      helperText: 'Optional. Split by finishing position '
                          '(PGA percentages, top 20) when the tournament '
                          'completes. Leave blank for no purse.',
                    ),
                    validator: (v) {
                      final text = v?.trim() ?? '';
                      if (text.isEmpty) return null;
                      final n = int.tryParse(text);
                      if (n == null || n < 0) {
                        return 'Enter a whole number of credits (0 or more)';
                      }
                      return null;
                    },
                  ),
                  const SizedBox(height: 12),
                  SeasonPicker(
                    activeSeasons: _activeSeasons,
                    value: _seasonId,
                    onChanged: (v) => setState(() => _seasonId = v),
                  ),
                  const SizedBox(height: 12),
                  Row(
                    children: [
                      Expanded(
                        child: DropdownButtonFormField<int>(
                          initialValue: _holes,
                          decoration: InputDecoration(
                            labelText: 'Holes',
                            border: const OutlineInputBorder(),
                            helperText: _course?.isNineHoleOnly == true
                                ? '9-hole course'
                                : _numRounds > 1
                                    ? 'Multi-round is 18 holes'
                                    : null,
                          ),
                          items: const [9, 18]
                              .map((h) => DropdownMenuItem(
                                  value: h, child: Text('$h holes')))
                              .toList(),
                          onChanged: _numRounds > 1 ||
                                  _course?.isNineHoleOnly == true
                              ? null
                              : (v) =>
                                  setState(() => _holes = v ?? 18),
                        ),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        flex: 2,
                        child: DropdownButtonFormField<GolfCourse>(
                          initialValue: _course,
                          decoration: const InputDecoration(
                            labelText: 'Course',
                            border: OutlineInputBorder(),
                          ),
                          isExpanded: true,
                          items: _courses
                              .map((c) => DropdownMenuItem(
                                    value: c,
                                    child: Text(c.name,
                                        overflow: TextOverflow.ellipsis),
                                  ))
                              .toList(),
                          onChanged: (v) => setState(() {
                            _course = v;
                            // 9-hole-only courses (Top of the Rock)
                            // force a single 9-hole round.
                            if (v != null && v.isNineHoleOnly) {
                              _holes = 9;
                              if (_numRounds > 1) {
                                _numRounds = 1;
                                _roundSettings =
                                    _roundSettings.sublist(0, 1);
                                _applyDefaultRoundDates();
                              }
                            }
                            _applyDefaultRoundCourses();
                          }),
                        ),
                      ),
                    ],
                  ),
                  if (_course != null) ...[
                    const SizedBox(height: 4),
                    Text('Par ${_course!.parTotal} · official Golf+ pars',
                        style: const TextStyle(
                            color: Colors.grey, fontSize: 12)),
                  ],
                  const SizedBox(height: 12),
                  Row(
                    children: [
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: () => _pickDate(true),
                          icon: const Icon(Icons.calendar_today, size: 16),
                          label: Text(_dateLabel(_startDate)),
                        ),
                      ),
                      const Padding(
                        padding: EdgeInsets.symmetric(horizontal: 8),
                        child: Text('→'),
                      ),
                      Expanded(
                        child: OutlinedButton.icon(
                          onPressed: () => _pickDate(false),
                          icon: const Icon(Icons.calendar_today, size: 16),
                          label: Text(_dateLabel(_endDate)),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 16),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Text('Rounds',
                          style: TextStyle(
                              fontSize: 16, fontWeight: FontWeight.bold)),
                      Row(
                        children: [
                          IconButton(
                            icon: const Icon(Icons.remove),
                            onPressed: _numRounds > 1
                                ? () => _setNumRounds(_numRounds - 1)
                                : null,
                          ),
                          Text('$_numRounds',
                              style: const TextStyle(
                                  fontSize: 18,
                                  fontWeight: FontWeight.bold)),
                          IconButton(
                            icon: const Icon(Icons.add),
                            onPressed: _numRounds < 5 &&
                                    _format != 'match' &&
                                    _course?.isNineHoleOnly != true
                                ? () => _setNumRounds(_numRounds + 1)
                                : null,
                          ),
                        ],
                      ),
                    ],
                  ),
                  if (_format == 'match')
                    const Text(
                        'Match play is single-round.',
                        style: TextStyle(color: Colors.grey, fontSize: 12)),
                  if (_course?.isNineHoleOnly == true)
                    const Text(
                        'This is a 9-hole course — single round, 9 holes.',
                        style: TextStyle(color: Colors.grey, fontSize: 12)),
                  if (_numRounds > 1) ...[
                    const Text(
                      'Each round starts on the tournament course — give any '
                      'round its own course below and its pars follow. '
                      'Green speed applies to all rounds.',
                      style: TextStyle(color: Colors.grey, fontSize: 12),
                    ),
                    if (_showRoundFormats)
                      const Text(
                        'Pick each round\'s format below — Scramble shares '
                        'one team card, Strokeplay sums each member\'s own card.',
                        style: TextStyle(color: Colors.grey, fontSize: 12),
                      ),
                    const SizedBox(height: 8),
                    for (var i = 0; i < _numRounds; i++) _roundCard(i),
                  ],
                  const SizedBox(height: 16),
                  Text(
                      _numRounds > 1
                          ? 'Green speed (all rounds)'
                          : 'Round settings',
                      style: const TextStyle(
                          fontSize: 16, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 8),
                  if (_numRounds == 1) ...[
                    Row(
                      children: [
                        Expanded(
                          child: DropdownButtonFormField<String>(
                            initialValue: _teePosition,
                            decoration: const InputDecoration(
                              labelText: 'Tees',
                              border: OutlineInputBorder(),
                              isDense: true,
                            ),
                            items: _tees.entries
                                .map((e) => DropdownMenuItem(
                                    value: e.key, child: Text(e.value)))
                                .toList(),
                            onChanged: (v) =>
                                setState(() => _teePosition = v ?? 'middle'),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: DropdownButtonFormField<String>(
                            initialValue: _pinPosition,
                            decoration: const InputDecoration(
                              labelText: 'Pins',
                              border: OutlineInputBorder(),
                              isDense: true,
                            ),
                            items: _pins.entries
                                .map((e) => DropdownMenuItem(
                                    value: e.key, child: Text(e.value)))
                                .toList(),
                            onChanged: (v) =>
                                setState(() => _pinPosition = v ?? 'white'),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    Row(
                      children: [
                        Expanded(
                          child: DropdownButtonFormField<String>(
                            initialValue: _windStrength,
                            decoration: const InputDecoration(
                              labelText: 'Wind',
                              border: OutlineInputBorder(),
                              isDense: true,
                            ),
                            items: _winds.entries
                                .map((e) => DropdownMenuItem(
                                    value: e.key, child: Text(e.value)))
                                .toList(),
                            onChanged: (v) => setState(
                                () => _windStrength = v ?? 'moderate'),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: DropdownButtonFormField<String>(
                            initialValue: _greenSpeed,
                            decoration: const InputDecoration(
                              labelText: 'Greens',
                              border: OutlineInputBorder(),
                              isDense: true,
                            ),
                            items: _greens.entries
                                .map((e) => DropdownMenuItem(
                                    value: e.key, child: Text(e.value)))
                                .toList(),
                            onChanged: (v) =>
                                setState(() => _greenSpeed = v ?? 'pro'),
                          ),
                        ),
                      ],
                    ),
                  ] else ...[
                    DropdownButtonFormField<String>(
                      initialValue: _greenSpeed,
                      decoration: const InputDecoration(
                        labelText: 'Greens',
                        border: OutlineInputBorder(),
                        isDense: true,
                      ),
                      items: _greens.entries
                          .map((e) => DropdownMenuItem(
                              value: e.key, child: Text(e.value)))
                          .toList(),
                      onChanged: (v) =>
                          setState(() => _greenSpeed = v ?? 'pro'),
                    ),
                  ],
                  const SizedBox(height: 12),
                  TextFormField(
                    controller: _descCtrl,
                    maxLines: 3,
                    decoration: const InputDecoration(
                      labelText: 'Description (optional)',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 20),
                  ElevatedButton.icon(
                    onPressed: _submitting ? null : _submit,
                    icon: _submitting
                        ? const SizedBox(
                            width: 18,
                            height: 18,
                            child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.add),
                    label: const Text('Create tournament'),
                    style: ElevatedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(vertical: 14),
                    ),
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    'Eligible players are added automatically. The bot '
                    'refreshes the Tee Sheet board within a minute.',
                    style: TextStyle(color: Colors.grey, fontSize: 12),
                    textAlign: TextAlign.center,
                  ),
                ],
              ),
            ),
    );
  }
}

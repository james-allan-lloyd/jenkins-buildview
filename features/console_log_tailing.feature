Feature: Following build console output stage by stage
  As a user watching a running build
  I want the console to show one stage's log at a time, tailing the active
  stage live
  So that I can see what's happening right now without scrolling through the
  entire build's combined output, and switching between stages is instant

  Background:
    Given I am on the build watch screen for a job

  Scenario: The console follows the currently active stage by default
    Given a build is in progress
    And a new leaf stage starts running
    Then the console is cleared
    And the console's title is set to that stage's name
    And console content is only ever that one stage's log, never the whole build's history concatenated together

  Scenario: Live tailing an active stage
    Given a build is in progress
    And the console is currently showing the active stage
    When more console output becomes available on the server
    Then only the new text is appended to the console
    And the cached copy of that stage's log grows to match

  Scenario: Caching a stage's log once downloaded
    Given a build is in progress
    And a stage's log has already been fetched, fully or partially
    When buildview polls that stage's log again
    Then only the text beyond what's already cached is treated as new
    And nothing already shown is re-rendered or re-appended

  Scenario: Viewing a finished stage's log
    Given a build is in progress
    And an earlier stage has already finished
    When I select that stage in the tree
    Then the console clears and shows that stage's log from cache, instantly, with no network request needed
    And the console stops auto-following the currently active stage

  Scenario: Returning to the live stage
    Given a build is in progress
    And I am viewing a finished stage's cached log
    And a different stage is currently active
    When I select the currently active stage in the tree
    Then the console resumes live tailing of that stage
    And auto-follow is re-enabled, so the console will follow future stages too

  # The underlying Jenkins API has no byte-offset/range parameter, so every
  # poll still re-downloads the full log over the wire -- streaming avoids
  # buffering it all into memory at once and avoids one huge blocking write
  # to the console, but doesn't reduce total bytes transferred.
  Scenario: Progressive rendering of a large log
    Given a stage's console log is large
    When buildview fetches it
    Then the response is streamed and rendered into the console incrementally, chunk by chunk, as it downloads
    And the UI is not blocked waiting for the entire log body before showing anything

  Scenario: A new build resets all caches
    Given buildview switches to following a new build
    Then all previously cached stage logs are discarded
    And the console is cleared and its title reset to the default
    And stage-following resets, so the new build's first stage is tailed live

  # Opening a build that had already finished before buildview started
  # watching it (as opposed to one we watched run to completion live) means
  # there's no "currently active" stage to tail -- so there's nothing to
  # gain by eagerly downloading every stage's log up front. Only the first
  # stage is fetched; the rest are left for on-demand fetching (see below).
  Scenario: Opening a job whose latest build had already finished
    Given the job's latest build was already complete before I opened this screen
    Then buildview does not eagerly download every stage's log
    And only the first leaf stage's log is fetched and shown in the console
    And no stage is treated as "currently live"

  Scenario: Selecting a never-downloaded stage of an already-finished build
    Given I opened an already-finished build, and only its first stage was downloaded
    When I select a later stage that hasn't been fetched yet
    Then that stage's log is fetched on demand and cached
    And stages I haven't selected remain un-downloaded

  # Symmetrical to the already-finished-build case above: a build that's
  # still running, but was already partway through before we started
  # following it (we opened/re-opened the screen rather than triggering the
  # build and watching it from stage one), can also have a backlog of
  # already-finished stages. There's no more value in replaying that backlog
  # than there is for a finished build's earlier stages.
  Scenario: Opening a job whose latest build was already partway through
    Given the job's latest build is still in progress
    And one or more of its leaf stages had already finished before I opened this screen
    Then those already-finished backlog stages are not eagerly downloaded
    And buildview jumps straight to the currently active leaf stage and follows it live
    And the skipped backlog stages are still fetchable on demand if I select them

  Scenario: A stage's raw output contains characters that look like markup
    Given a stage's console log contains literal square brackets, e.g. a tool printing a file list like "[/path/a.json, /other/path/b.json]"
    When that log is rendered into the console
    Then the text is shown exactly as-is
    And it is never misinterpreted as styling syntax, however it's bracketed

  # Common when a build step colours its own output (many CLI tools do this
  # automatically, and Jenkins' AnsiColor plugin injects these codes too).
  # The stages/log endpoint returns the raw bytes as-is, codes included --
  # buildview decodes them itself rather than showing the escape sequences
  # as literal garbage or leaving them inert.
  Scenario: A stage's raw output contains ANSI colour/style codes
    Given a stage's console log contains raw ANSI escape codes
    When that log is rendered into the console
    Then the text is shown with the corresponding colours and styles applied
    And the raw escape codes themselves are not visible in the console
    And a style opened on one line that isn't reset carries over correctly to the following lines

  # The stages/log endpoint has no way to signal "this line isn't finished
  # yet" -- it just returns however much text exists right now. Deciding a
  # line is "done" too early would mean decoding (and rendering) it a second
  # time once the rest of the line arrives.
  Scenario: A line is still being written when buildview polls
    Given the latest fetched text for the active stage ends mid-line, with no trailing newline
    Then that trailing partial line is held back, not decoded or shown yet
    When a later poll completes that line
    Then the whole line is decoded and shown at once, correctly styled
    And it is not duplicated or shown twice

  Scenario: A stage finishes with an unterminated final line
    Given a stage has finished
    And its last line of output has no trailing newline
    Then that final line is still decoded and shown, since no more text is coming for it

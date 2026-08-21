Feature: Logging in to a Jenkins or AWX server
  As a user with no saved credentials, or credentials that no longer work
  I want to enter my server, username and API token/password
  So that buildview can authenticate me and remember me for next time

  Background:
    Given buildview was started with no job URL on the command line

  Scenario: First run, no saved credentials
    Given no credentials are stored for any server
    When the app starts
    Then I see the login screen
    And the server field is focused

  Scenario: Successful login
    Given I am on the login screen
    When I enter a server URL, username and API token
    And I submit the form
    Then buildview validates the credentials by calling "/whoAmI/api/json"
    And I am taken to the job browser screen
    And my credentials are saved for next time

  Scenario: Submitting the form
    Given I am on the login screen with all three fields filled in
    When I press Enter in any field, or click the "Login" button
    Then the same validation and login flow runs

  Scenario: Missing fields
    Given I am on the login screen
    When I submit the form with the server, username, or token left blank
    Then I see "Please fill in server, username and token"
    And I remain on the login screen

  Scenario: Invalid credentials or unreachable server
    Given I am on the login screen
    When I enter a server URL, username and API token
    And the server rejects them, or can't be reached
    Then I see "Login failed: invalid credentials or unreachable server"
    And I remain on the login screen

  Scenario: Returning with credentials that still work
    Given credentials were saved on a previous run
    And the saved server still accepts them
    When the app starts
    Then I skip the login screen entirely
    And I am taken directly to the job browser screen

  Scenario: Returning with credentials that no longer work
    Given credentials were saved on a previous run
    And the saved server now rejects them (e.g. a revoked token)
    When the app starts
    Then I see the login screen

  Scenario: Server type is detected automatically
    Given I am on the login screen
    When I enter a server URL and move focus away from the field
    Then buildview probes the server for a Jenkins or AWX fingerprint, without needing credentials
    And the "AWX" checkbox is set (or left unset) to match what was detected
    And a status message reports what was detected

  Scenario: Server type can't be auto-detected
    Given I am on the login screen
    When I enter a server URL and move focus away from the field
    And neither a Jenkins nor an AWX fingerprint is found (or the server is unreachable)
    Then I see a message asking me to check the "AWX" checkbox myself if this is an AWX server
    And the checkbox is left as-is rather than being guessed

  Scenario: Overriding the detected server type
    Given auto-detection has set the "AWX" checkbox to a value
    When I manually toggle the checkbox before submitting
    Then my manual choice is used instead of the detected one

  Scenario: Logging in to an AWX server
    Given I am on the login screen
    When I enter a server URL, username and password/token
    And the "AWX" checkbox is checked
    And I submit the form
    Then buildview validates the credentials by calling "/api/v2/me/"
    And I am taken to the job browser screen
    And my credentials, including the AWX server type, are saved for next time

"""Pydantic v2 models for football-data.org v4 responses."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class FootballDataArea(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    name: str | None = None
    code: str | None = None
    flag: str | None = None


class FootballDataCompetition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    name: str
    code: str
    type: str | None = None
    emblem: str | None = None


class FootballDataSeason(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    startDate: str | None = None
    endDate: str | None = None
    currentMatchday: int | None = None


class FootballDataTeamRef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    name: str | None = None
    shortName: str | None = None
    tla: str | None = None
    crest: str | None = None


class FootballDataGoals(BaseModel):
    model_config = ConfigDict(extra="ignore")

    home: int | None = None
    away: int | None = None


class FootballDataScore(BaseModel):
    model_config = ConfigDict(extra="ignore")

    winner: str | None = None
    duration: str | None = None
    fullTime: FootballDataGoals = Field(default_factory=FootballDataGoals)
    halfTime: FootballDataGoals = Field(default_factory=FootballDataGoals)


class FootballDataReferee(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    name: str | None = None
    type: str | None = None
    nationality: str | None = None


class FootballDataMatchItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: int
    utcDate: datetime
    status: str
    matchday: int | None = None
    stage: str | None = None
    group: str | None = None
    venue: str | None = None
    homeTeam: FootballDataTeamRef
    awayTeam: FootballDataTeamRef
    score: FootballDataScore = Field(default_factory=FootballDataScore)
    referees: list[FootballDataReferee] = Field(default_factory=list)


class FootballDataMatchesResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    competition: FootballDataCompetition | None = None
    matches: list[FootballDataMatchItem] = Field(default_factory=list)
